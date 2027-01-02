from pathlib import Path, PurePosixPath
from typing import Final, assert_never
lazy from collections.abc import Iterable, Iterator

from std import blocking
from std.collections import FrozenList, OrderedSequence
from std.result import Err, Ok, Steps, do
from std.schema import Malformed

from checks.base.git_index import File, project, project_entries
from checks.base.sides import Language, language_of
from checks.base.values import Reason, Skipped, Verdict
from checks.languages.judging import readable
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Whole
from checks.plan.parts import load
from checks.rules.docs.doc_links import scope_of
from checks.runtime.schemas import decode_parts
lazy from checks.base.git_index import Entry, GitFailure, Snapshot
lazy from checks.plan.declaration import Context, WholeStep
lazy from checks.rules.docs.doc_links import Scope


@do
def parts_of(
    context: Context,
    *,
    folder: Path,
) -> Steps[Iterator[PurePosixPath], Malformed]:
    text = yield from readable(folder, path=CHECKS_TOML)
    loaded = load(
        decode_parts(text) if text is not None else None,
        languages=FrozenList.of(context.languages),
    )
    return (part.path for part in loaded.entries)


@do
def scoped(context: Context, *, taken: Snapshot) -> Steps[Scope, Malformed]:
    return scope_of(
        (entry.path for entry in taken.worktree),
        prefix=PurePosixPath(taken.prefix),
        parts=(yield from parts_of(context, folder=taken.root)),
    )


scope_read: Final = blocking.step(scoped)


def owned(scope: Scope, *, entries: Iterable[Entry]) -> OrderedSequence[Entry]:
    return FrozenList.of(entry for entry in entries if scope.owns(entry.path))


def unworked(failure: GitFailure) -> Verdict:
    return Verdict(status=Skipped(reason=Reason(text=failure.message)))


def worktree_step(context: Context, *, step: WholeStep) -> Whole | Verdict:
    match context.snapshot:
        case Ok():
            return Whole(run=step)
        case Err(failure):
            return unworked(failure)
        case _:
            assert_never(context.snapshot)


def files(entries: Iterable[Entry]) -> Iterator[File]:
    return (
        File(path=entry.path, blob=f"{entry.mode} {entry.blob}")
        for entry in entries
    )


def written_in(
    context: Context,
    *,
    language: Language,
) -> Iterator[PurePosixPath]:
    match context.snapshot:
        case Err():
            return iter(())
        case returned:
            taken = returned.value
    return (
        entry.path
        for entry in project(taken)
        if language_of(entry.path, languages=context.languages) == language
    )


def tracked_paths(context: Context) -> OrderedSequence[PurePosixPath]:
    return FrozenList.of(
        entry.path for entry in project_entries(context.snapshot)
    )
