from dataclasses import replace
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Mapping, Sequence

from checks.base import values
from checks.base.mutation import Tally
from checks.base.values import Outcome, matches
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from checks.plan.declaration import Definition

from standards_typescript.rules.catalog import TYPESCRIPT_CODE
from standards_typescript.rules.layering import alternatives
from standards_typescript.rules.reports import (
    UNSCORED,
    StrykerFile,
    StrykerMutant,
    relative,
    stryker_tally,
    survivor,
)


def globbed(path: str, *, globs: Sequence[str]) -> bool:
    return any(
        matches(path, glob=alternative)
        for glob in globs
        for alternative in alternatives(glob)
    )


def mutated_by(path: str, *, globs: Sequence[str]) -> bool:
    return globbed(
        path,
        globs=FrozenList(glob for glob in globs if not glob.startswith("!")),
    ) and not globbed(
        path,
        globs=FrozenList(glob[1:] for glob in globs if glob.startswith("!")),
    )


def mutable(scripts: Sequence[str], *, globs: Sequence[str]) -> FrozenList[str]:
    return FrozenList(
        path
        for path in scripts
        if TYPESCRIPT_CODE.side(path) == "sources"
        and mutated_by(path, globs=globs)
    )


def mutated_ranges(definitions: Sequence[Definition]) -> FrozenList[str]:
    return FrozenList(
        f"{definition.path}:{definition.first}-{definition.last}"
        for definition in definitions
    )


def holder(
    definitions: Sequence[Definition],
    *,
    path: str,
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
    measured: bool = False
    definition: Definition
    tally: Tally
    survivors: FrozenList[values.Finding]


def placed_survivor(
    found: values.Finding,
    *,
    definition: Definition,
) -> values.Finding:
    return replace(
        found,
        message=f"{found.message} (line {found.line})",
        line=definition.first,
    )


@final
@record
class Placed:
    held: Definition
    path: str
    mutant: StrykerMutant


def placed_in(
    file: StrykerFile,
    *,
    path: str,
    definitions: Sequence[Definition],
) -> FrozenList[Placed]:
    return FrozenList(
        Placed(held=held, path=path, mutant=mutant)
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
    files: Mapping[str, StrykerFile],
    *,
    root: str,
    definitions: Sequence[Definition],
) -> FrozenList[FunctionMutants]:
    placed = FrozenList(
        found
        for name, file in files.items()
        for found in placed_in(
            file,
            path=relative(root, path=name),
            definitions=definitions,
        )
    )
    return FrozenList(
        FunctionMutants(
            definition=definition,
            measured=all(
                each.mutant.status
                in {
                    "Survived",
                    "Killed",
                    "NoCoverage",
                    "Ignored",
                    "CompileError",
                }
                for each in placed
                if each.held == definition
            ),
            tally=stryker_tally(
                FrozenList(
                    each.mutant.status
                    for each in placed
                    if each.held == definition
                ),
            ),
            survivors=FrozenList(
                placed_survivor(
                    survivor(each.path, mutant=each.mutant, fate=fate),
                    definition=definition,
                )
                for each in placed
                if each.held == definition
                and (fate := UNSCORED.get(each.mutant.status)) is not None
            ),
        )
        for definition in definitions
    )


def untested(definitions: Sequence[Definition]) -> FrozenList[FunctionMutants]:
    return FrozenList(
        FunctionMutants(
            definition=definition,
            tally=Tally(uncovered=1),
            survivors=FrozenList((
                values.Finding(
                    rule="stryker/NoCoverage",
                    message="no test imports it",
                    path=PurePosixPath(definition.path),
                    line=definition.first,
                ),
            )),
        )
        for definition in definitions
    )


def scored(mutants: Sequence[FunctionMutants], *, status: int) -> Outcome:
    return Outcome(
        survivors=FrozenOrderedDict(
            (each.definition.scope, each.tally.survived)
            for each in mutants
            if each.measured
        ),
        lines=FrozenList((
            *(
                f"{each.definition.scope}: {each.tally.text()}"
                for each in mutants
            ),
            *(
                f"{each.definition.scope}: {found.message}"
                for each in mutants
                for found in each.survivors
            ),
        )),
        status=status,
    )
