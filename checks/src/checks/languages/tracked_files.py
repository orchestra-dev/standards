from functools import partial
from pathlib import PurePosixPath
from typing import Never
lazy from collections.abc import Iterator

import std.effect
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Steps, do
from std.schema import Malformed

from checks.base.git_index import project
from checks.base.sides import Language, language_of
from checks.base.values import Failed, Outcome, Reason, Verdict
from checks.languages.checkout import (
    files,
    owned,
    scoped,
    unworked,
    worktree_step,
)
from checks.languages.judging import (
    checkers_of,
    exceptions_at,
    readable,
    ruled,
    undecoded,
)
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Check
from checks.plan.parts import coverage, load
from checks.plan.units import WHOLE
from checks.rules.repository import script_mode
from checks.rules.repository.script_mode import Modes
from checks.runtime.git import scripts, shebangs, tracks_modes
from checks.runtime.schemas import decode_parts
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.git_index import Entry, GitFailure, Snapshot
lazy from checks.plan.declaration import Context, WholeStep


def tracked(taken: Snapshot) -> FrozenList[Entry]:
    return taken.worktree if tracks_modes(taken.root) else FrozenList()


@blocking.step
@do
def modes_of(
    context: Context,
    *,
    taken: Snapshot,
) -> Steps[Modes, GitFailure | Malformed]:
    scope = yield from scoped(context, taken=taken)
    index = owned(scope, entries=taken.index)
    worktree = owned(scope, entries=tracked(taken))
    staged = yield from shebangs(taken.root, among=index)
    unstaged = yield from scripts(taken.root, among=worktree)
    return Modes(
        index=FrozenList.of(files(index)),
        scripts=FrozenOrderedSet.of(staged),
        worktree=FrozenList.of(files(worktree)),
        worktree_scripts=unstaged,
        shebangs=FrozenOrderedDict.of(staged),
    )


@std.effect.do
def executable(context: Context) -> std.effect.Steps[Verdict, Never]:
    match context.snapshot:
        case Err(error):
            return unworked(error)
        case returned:
            taken = returned.value
    match (yield from (context >> modes_of(taken=taken)).merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="mode", error=error)
            )
            return failure
        case GitFailure() as error:
            return Verdict(status=Failed(reason=Reason(text=error.message)))
        case checked_modes:
            pass

    @do
    def mode_outcome() -> Steps[Outcome, Malformed]:
        exceptions = yield from exceptions_at(taken.root)
        return script_mode.checked(checked_modes, exceptions=exceptions)

    verdict = yield from (context >> ruled(check="mode", judge=mode_outcome))
    return verdict


def project_paths(
    context: Context,
    *,
    taken: Snapshot,
) -> OrderedMapping[PurePosixPath, Language]:
    return FrozenOrderedDict.of_pairs(
        (entry.path, language)
        for entry in project(taken)
        if (language := language_of(entry.path, languages=context.languages))
    )


def declared_coverage(
    paths: OrderedMapping[PurePosixPath, Language],
    *,
    declared: str | None,
    excepted: Exceptions,
    languages: OrderedSequence[Language],
) -> Outcome:
    loaded = load(
        decode_parts(declared) if declared is not None else None,
        languages=languages,
    )
    return coverage(loaded, paths=paths, exceptions=excepted)


@do
def coverage_outcome(
    context: Context,
    *,
    taken: Snapshot,
) -> Steps[Outcome, Malformed]:
    return declared_coverage(
        project_paths(context, taken=taken),
        declared=(yield from readable(context.project, path=CHECKS_TOML)),
        excepted=(yield from exceptions_at(context.project)),
        languages=FrozenList.of(context.languages),
    )


@std.effect.do
def covered(context: Context) -> std.effect.Steps[Verdict, Never]:
    match context.snapshot:
        case Err(error):
            return unworked(error)
        case returned:
            taken = returned.value

    judge = partial(coverage_outcome, context, taken=taken)
    verdict = yield from (context >> ruled(check="parts", judge=judge))
    return verdict


def checks(context: Context) -> Iterator[Check]:
    worktree_checks = FrozenOrderedDict[str, WholeStep](
        ("mode", executable), ("parts", covered)
    )
    return (
        Check(
            name=check,
            run=worktree_step(context, step=step),
            checkers=checkers_of(step),
            units=WHOLE,
        )
        for check, step in worktree_checks.items()
    )
