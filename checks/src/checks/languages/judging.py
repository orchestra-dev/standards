from functools import partial
from pathlib import Path, PurePath
from typing import Final, Never, TypeIs
lazy from collections.abc import Callable, Iterable

import std.effect
import std.result
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.files import File, Log, ensured_directory
from std.record import amend, to
from std.result import (
    Err,
    Ok,
    Result,
    Steps,
    catching,
    collected,
    do,
    raised,
)
from std.schema import Malformed
from std.stream import step

from checks.base.exceptions import EXCEPTIONS, load
from checks.base.modules import module_name
from checks.base.values import Failed, Outcome, Reason, Verdict
from checks.plan import end_to_end
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Checker
from checks.plan.end_to_end import EndToEnd
from checks.plan.verdicts import verdict_of
from checks.runtime.git import resolved, shown, untracked
from checks.runtime.process import kept
from checks.runtime.runner import log_of
from checks.runtime.schemas import decode_checks, decode_exceptions
lazy from checks.base.exceptions import Exceptions
lazy from checks.plan.declaration import Context

type Judge = Callable[[], Result[Outcome, Malformed]]


PARENT: Final = "HEAD^1"


def readable(root: Path, *, path: PurePath) -> Result[str | None, Malformed]:
    found = root / path
    if not found.is_file():
        return Ok(None)
    return decoded_text(found.read_bytes(), path=path)


text_read: Final = blocking.step(readable)


def decoded_text(contents: bytes, *, path: PurePath) -> Result[str, Malformed]:
    unreadable = partial(unreadable_at, path=path)
    return utf8(contents).failing_as(unreadable)


@catching(UnicodeDecodeError)
def utf8(contents: bytes) -> str:
    return contents.decode().replace("\r\n", "\n")


def unreadable_at(error: UnicodeDecodeError, *, path: PurePath) -> Malformed:
    return Malformed(
        message=f"{path} is not UTF-8: {error.reason} at byte {error.start}"
    )


@do
def readable_texts[P: PurePath](
    root: Path,
    *,
    paths: Iterable[P],
) -> Steps[FrozenOrderedDict[P, str], Malformed]:
    @do
    def entry(path: P) -> Steps[tuple[P, str | None], Malformed]:
        text = yield from readable(root, path=path)
        return path, text

    entries = yield from collected(
        entry(path) for path in FrozenOrderedSet.of(paths)
    )
    return FrozenOrderedDict.of_pairs(
        (path, text) for path, text in entries if text is not None
    )


texts_read: Final = blocking.step(readable_texts)


def loaded_exceptions(text: str | None) -> Exceptions:
    return load(decode_exceptions(text) if text is not None else None)


@std.result.do
def exceptions_at(root: Path) -> std.result.Steps[Exceptions, Malformed]:
    if untracked(root, name=EXCEPTIONS):
        return load(None)
    text = yield from readable(root, path=EXCEPTIONS)
    return loaded_exceptions(text)


exceptions_read: Final = blocking.step(exceptions_at)


@std.result.do
def parent_exceptions_at(
    root: Path,
) -> std.result.Steps[Exceptions | None, Malformed]:
    if resolved(root, revision=PARENT) is None:
        return None
    contents = shown(root, revision=PARENT, path=EXCEPTIONS)
    if contents is None:
        return load(None)
    text = yield from decoded_text(contents, path=EXCEPTIONS)
    return loaded_exceptions(text)


@do
def end_to_end_at(context: Context) -> Steps[EndToEnd, Malformed]:
    match context.snapshot:
        case Err():
            return EndToEnd(suites=FrozenList(), problems=FrozenList())
        case snapshot:
            taken = snapshot.value
    root = taken.root
    text = (
        None
        if untracked(root, name=CHECKS_TOML)
        else (yield from readable(root, path=CHECKS_TOML))
    )
    loaded = end_to_end.load(
        decode_checks(text) if text is not None else None,
        files=FrozenOrderedSet.of(
            entry.path.as_posix() for entry in taken.worktree
        ),
    )
    return EndToEnd(
        suites=FrozenList.of(end_to_end.within(loaded, prefix=taken.prefix)),
        problems=loaded.problems,
    )


@step
@std.effect.do
def told(
    context: Context,
    *,
    check: str,
    outcome: Outcome,
) -> std.effect.Steps[Verdict, Never]:
    lines = "".join(f"{line}\n" for line in outcome.lines)
    log = Log(log_of(context, name=check))
    yield from kept(log, text=lines.encode())
    return amend(
        verdict_of(outcome.status, findings=outcome.findings),
        to(
            Verdict,
            survivors=outcome.survivors,
        ),
    )


@step
@std.effect.do
def undecoded(
    context: Context,
    *,
    check: str,
    error: Malformed,
) -> std.effect.Steps[Verdict, Never]:
    outcome = Outcome(
        lines=FrozenList(f"{check}: {error.message}"),
        status=1,
    )
    verdict = yield from (context >> told(check=check, outcome=outcome))
    return amend(
        verdict, to(Verdict, status=Failed(reason=Reason(text=error.message)))
    )


@step
@std.effect.do
def applied(
    context: Context,
    *,
    check: str,
    result: Result[Outcome, Malformed],
) -> std.effect.Steps[Outcome | Verdict, Never]:
    match result:
        case Err(error):
            failure = yield from (
                context >> undecoded(check=check, error=error)
            )
            return failure
        case found:
            outcome = found.value
    for path, text in outcome.writes.items():
        yield from written(context.project / path, text=text)
    return outcome


@std.effect.effect
async def written(path: Path, *, text: str) -> Result[None, Never]:
    _ = raised(await (path.parent >> ensured_directory))
    return await kept(File(path), text=text.encode())


@std.effect.effect
async def result_of(
    judge: Judge,
) -> Result[Result[Outcome, Malformed], Never]:
    return Ok(await blocking.call(judge))


@step
@std.effect.do
def ruled(
    context: Context,
    *,
    check: str,
    judge: Judge,
) -> std.effect.Steps[Verdict, Never]:
    result = yield from result_of(judge)
    verdict = yield from (context >> judged(check=check, result=result))
    return verdict


@step
@std.effect.do
def judged(
    context: Context,
    *,
    check: str,
    result: Result[Outcome, Malformed],
) -> std.effect.Steps[Verdict, Never]:
    match (yield from (context >> applied(check=check, result=result))):
        case Verdict() as verdict:
            return verdict
        case outcome:
            told_verdict = yield from (
                context >> told(check=check, outcome=outcome)
            )
            return told_verdict


def bound[**P, R](function: Callable[P, R]) -> TypeIs[partial[R]]:
    return isinstance(function, partial)


def checkers_of[**P, R](function: Callable[P, R]) -> OrderedSequence[Checker]:
    if not bound(function):
        return FrozenList(
            Checker(
                module=module_name(function.__module__),
                qualname=function.__qualname__,
            )
        )
    return FrozenList.of(
        checker
        for each in (function.func, *function.args, *function.keywords.values())
        if callable(each)
        for checker in checkers_of(each)
    )


@step
@std.effect.do
def accepted(
    context: Context,
    *,
    check: str,
    judge: Judge,
) -> std.effect.Steps[Outcome, Verdict]:
    result = yield from result_of(judge)
    match (yield from (context >> applied(check=check, result=result))):
        case Verdict() as verdict:
            failed = yield from Err(verdict)
            return failed
        case outcome if outcome.status:
            told_verdict = yield from (
                context >> told(check=check, outcome=outcome)
            )
            failed = yield from Err(told_verdict)
            return failed
        case outcome:
            return outcome


def text_of(path: Path) -> str:
    return path.read_bytes().decode() if path.is_file() else ""
