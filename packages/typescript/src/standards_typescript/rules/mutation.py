from pathlib import PurePath, PurePosixPath
from typing import Literal, final
lazy from collections.abc import Iterable, Iterator

from checks.base import values
from checks.base.mutation import Tally
from checks.base.values import Finding, Outcome, matches
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, record, to
lazy from checks.plan.declaration import Definition

from standards_typescript.rules.catalog import TYPESCRIPT_CODE
from standards_typescript.rules.layering import alternatives
from standards_typescript.rules.reports import (
    STRYKER_FINISHED,
    UNSCORED,
    StrykerFile,
    StrykerMutant,
    relative,
    stryker_tally,
    survivor,
)


def globbed(path: PurePosixPath, *, globs: Iterable[str]) -> bool:
    return any(
        matches(path, glob=alternative)
        for glob in globs
        for alternative in alternatives(glob)
    )


def mutated_by(path: PurePosixPath, *, globs: OrderedSequence[str]) -> bool:
    return globbed(
        path,
        globs=FrozenList.of(glob for glob in globs if not glob.startswith("!")),
    ) and not globbed(
        path,
        globs=FrozenList.of(glob[1:] for glob in globs if glob.startswith("!")),
    )


def mutable(
    scripts: Iterable[PurePosixPath],
    *,
    globs: OrderedSequence[str],
) -> Iterator[PurePosixPath]:
    return (
        path
        for path in scripts
        if TYPESCRIPT_CODE.side(path) == "sources"
        and mutated_by(path, globs=globs)
    )


def mutated_ranges(definitions: Iterable[Definition]) -> Iterator[str]:
    return (
        f"{definition.path}:{definition.first}-{definition.last}"
        for definition in definitions
    )


def holder(
    definitions: OrderedSequence[Definition],
    *,
    path: PurePosixPath,
    line: int,
) -> Definition | None:
    return min(
        (
            definition
            for definition in definitions
            if definition.path == path
            and definition.first <= line <= definition.last
        ),
        key=Definition.lines,
        default=None,
    )


@final
@record
class FunctionMutants:
    measurement: Literal["complete", "incomplete", "untested"] = "untested"
    definition: Definition
    tally: Tally
    survivors: FrozenList[values.Finding]


def placed_survivor(
    found: values.Finding,
    *,
    definition: Definition,
) -> values.Finding:
    return amend(
        found,
        to(
            Finding,
            message=f"{found.message} (line {found.line})",
            line=definition.first,
        ),
    )


@final
@record
class Placed:
    held: Definition
    mutant: StrykerMutant


def placed_in(
    file: StrykerFile,
    *,
    path: PurePosixPath,
    definitions: OrderedSequence[Definition],
) -> Iterator[Placed]:
    return (
        Placed(held=held, mutant=mutant)
        for mutant in file.mutants
        if (
            held := holder(
                definitions,
                path=path,
                line=mutant.location.start.line,
            )
        )
        is not None
    )


def function_mutants(
    files: OrderedMapping[PurePosixPath, StrykerFile],
    *,
    root: PurePath,
    definitions: OrderedSequence[Definition],
) -> OrderedSequence[FunctionMutants]:
    placed = FrozenList.of(
        found
        for name, file in files.items()
        for found in placed_in(
            file,
            path=relative(root, name=name),
            definitions=definitions,
        )
    )
    return FrozenList.of(
        FunctionMutants(
            definition=definition,
            measurement="complete"
            if all(
                each.mutant.status in STRYKER_FINISHED
                for each in placed
                if each.held == definition
            )
            else "incomplete",
            tally=stryker_tally(
                FrozenList.of(
                    each.mutant.status
                    for each in placed
                    if each.held == definition
                ),
            ),
            survivors=FrozenList.of(
                placed_survivor(
                    survivor(definition.path, mutant=each.mutant, fate=fate),
                    definition=definition,
                )
                for each in placed
                if each.held == definition
                and (fate := UNSCORED.get(each.mutant.status)) is not None
            ),
        )
        for definition in definitions
    )


def untested(
    definitions: Iterable[Definition],
) -> OrderedSequence[FunctionMutants]:
    return FrozenList.of(
        FunctionMutants(
            definition=definition,
            tally=Tally(uncovered=1),
            survivors=FrozenList(
                values.Finding(
                    rule="stryker/NoCoverage",
                    message="no test imports it",
                    path=definition.path,
                    line=definition.first,
                )
            ),
        )
        for definition in definitions
    )


def scored(
    mutants: OrderedSequence[FunctionMutants],
    *,
    status: int,
) -> Outcome:
    return Outcome(
        survivors=FrozenOrderedDict.of_pairs(
            (each.definition.scope, each.tally.survived)
            for each in mutants
            if each.measurement == "complete"
        ),
        lines=FrozenList(
            *(
                f"{each.definition.scope}: {each.tally.text()}"
                for each in mutants
            ),
            *(
                f"{each.definition.scope}: {found.message}"
                for each in mutants
                for found in each.survivors
            ),
        ),
        status=status,
    )
