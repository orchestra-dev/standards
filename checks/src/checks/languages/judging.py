from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Never, TypeIs
lazy from collections.abc import Callable, Iterable

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err, Ok, Result, catching, value
from std.schema import Malformed
lazy from std.collections import OrderedSequence

from checks.base.exceptions import EXCEPTIONS, load
from checks.base.modules import module_name
from checks.base.values import Outcome, Verdict
from checks.plan import end_to_end
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Checker, UnreadableError
from checks.plan.end_to_end import EndToEnd
from checks.plan.verdicts import verdict_of
from checks.runtime.git import resolved, shown, untracked
from checks.runtime.runner import log_of
from checks.runtime.schemas import decode_checks, decode_exceptions
lazy from checks.base.exceptions import Exceptions
lazy from checks.plan.declaration import Context

type Judge = Callable[[], Result[Outcome, Malformed]]

PARENT: Final = "HEAD^1"


def readable(root: str, *, path: str) -> Result[str | None, UnreadableError]:
    found = Path(root, path)
    if not found.is_file():
        return Ok(None)
    unreadable = partial(unreadable_at, path=path)
    return decoded_text(found).failing_as(unreadable)


@catching(UnicodeDecodeError)
def decoded_text(found: Path) -> str | None:
    return found.read_bytes().decode().replace("\r\n", "\n")


def unreadable_at(error: UnicodeDecodeError, *, path: str) -> UnreadableError:
    return UnreadableError(path=path, cause=error)


def raise_unreadable(error: UnreadableError) -> Result[Never, Never]:
    raise error


def read(root: str, *, path: str) -> str | None:
    found = readable(root, path=path) | raise_unreadable
    return value(found)


def readable_texts[P: (str, PurePosixPath)](
    root: str,
    *,
    paths: Iterable[P],
) -> Result[FrozenOrderedDict[P, str], UnreadableError]:
    found = FrozenOrderedDict(
        (path, readable(root, path=str(path)))
        for path in FrozenOrderedSet(paths)
    )
    failed = next(
        (loaded for loaded in found.values() if isinstance(loaded, Err)),
        None,
    )
    if failed is not None:
        return Err(failed.error)
    return Ok(
        FrozenOrderedDict(
            (path, loaded.value)
            for path, loaded in found.items()
            if isinstance(loaded, Ok) and loaded.value is not None
        ),
    )


def texts[P: (str, PurePosixPath)](
    root: str,
    *,
    paths: Iterable[P],
) -> FrozenOrderedDict[P, str]:
    found = readable_texts(root, paths=paths) | raise_unreadable
    return value(found)


def exceptions_at(root: str) -> Exceptions:
    text = (
        None
        if untracked(root, name=EXCEPTIONS)
        else read(root, path=EXCEPTIONS)
    )
    return load(decode_exceptions(text) if text is not None else None)


def parent_exceptions_at(root: str) -> Exceptions | None:
    if resolved(root, revision=PARENT) is None:
        return None
    text = shown(root, revision=PARENT, path=EXCEPTIONS)
    return load(decode_exceptions(text.decode()) if text is not None else None)


def end_to_end_at(context: Context) -> EndToEnd:
    match context.snapshot:
        case Err():
            return EndToEnd(suites=FrozenList(), problems=FrozenList())
        case snapshot:
            taken = snapshot.value
    text = (
        None
        if untracked(taken.root, name=CHECKS_TOML)
        else read(taken.root, path=CHECKS_TOML)
    )
    loaded = end_to_end.load(
        decode_checks(text) if text is not None else None,
        files=FrozenOrderedSet(
            entry.path.as_posix() for entry in taken.worktree
        ),
    )
    return EndToEnd(
        suites=FrozenList(end_to_end.within(loaded, prefix=taken.prefix)),
        problems=loaded.problems,
    )


def told(context: Context, *, check: str, outcome: Outcome) -> Verdict:
    with Path(log_of(context, name=check)).open("ab") as log:
        _ = log.write("".join(f"{line}\n" for line in outcome.lines).encode())
    return replace(
        verdict_of(outcome.status, findings=outcome.findings),
        survivors=outcome.survivors,
    )


def undecoded(context: Context, *, check: str, error: Malformed) -> Verdict:
    return told(
        context,
        check=check,
        outcome=Outcome(
            lines=FrozenList((f"{check}: {error.message}",)),
            status=1,
        ),
    )


def applied(context: Context, *, check: str, judge: Judge) -> Outcome | Verdict:
    match judge():
        case Err(error):
            return undecoded(context, check=check, error=error)
        case found:
            outcome = found.value
    for path, text in outcome.writes.items():
        target = Path(context.project, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        _ = target.write_bytes(text.encode())
    return outcome


def ruled(context: Context, *, check: str, judge: Judge) -> Verdict:
    match applied(context, check=check, judge=judge):
        case Verdict() as verdict:
            return verdict
        case outcome:
            return told(context, check=check, outcome=outcome)


def bound[**P, R](function: Callable[P, R]) -> TypeIs[partial[R]]:
    return isinstance(function, partial)


def checkers_of[**P, R](function: Callable[P, R]) -> OrderedSequence[Checker]:
    if not bound(function):
        return FrozenList((
            Checker(
                module=module_name(function.__module__),
                qualname=function.__qualname__,
            ),
        ))
    return FrozenList(
        checker
        for each in (function.func, *function.args, *function.keywords.values())
        if callable(each)
        for checker in checkers_of(each)
    )
