from dataclasses import field, replace
from pathlib import PurePosixPath
from typing import Literal, final
lazy from collections.abc import Mapping, Sequence

from checks.base import values
from checks.base.exceptions import MUTATION, Exceptions
from checks.base.items import UNNAMED
from checks.base.mutation import Tally
from checks.base.stale import Finding, stale_exceptions
from checks.base.values import Failed, Outcome, Verdict, matches, normalized
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.plan.declaration import Definition

from standards_typescript.rules.catalog import TYPESCRIPT_CODE
from standards_typescript.rules.layering import Layer, Mapped, alternatives
from standards_typescript.rules.reports import (
    UNSCORED,
    StrykerFile,
    StrykerMutant,
    relative,
    stryker_tally,
    survivor,
)
from standards_typescript.rules.staleness import audited_entries, result


@final
@record
class Mutant:
    status: Literal[
        "Pending",
        "Killed",
        "Timeout",
        "Survived",
        "NoCoverage",
        "RuntimeError",
        "CompileError",
        "Ignored",
    ]


@final
@record
class MutationFile:
    mutants: Sequence[Mutant]


@final
@record
class MutationReport:
    files: Mapping[str, MutationFile]


def mutation_scope(scope: Sequence[str], *, cwd: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        normalized(path).removeprefix(f"{normalized(cwd)}/") for path in scope
    )


@final
@record
class MutationRun:
    report: Result[MutationReport, Malformed]
    scope: Result[Sequence[str], Malformed]
    cwd: str
    layer_maps: FrozenList[Result[Sequence[Mapped], Malformed]] = field(
        default_factory=FrozenList
    )
    files: FrozenList[PurePosixPath] = field(default_factory=FrozenList)


def mutation(
    ran: MutationRun, *, exceptions: Exceptions
) -> Result[Outcome, Malformed]:
    report = ran.report
    if isinstance(report, Err):
        return Err(report.error)
    scope = ran.scope
    if isinstance(scope, Err):
        return Err(scope.error)
    layer_maps = collected(ran.layer_maps)
    if isinstance(layer_maps, Err):
        return Err(layer_maps.error)
    files = report.value.files
    checked = mutation_scope(scope.value, cwd=ran.cwd)
    candidates = FrozenList(file.as_posix() for file in ran.files) + FrozenList(
        item.path.as_posix()
        for layer_map in layer_maps.value
        for item in layer_map
        if item.layer == Layer.CORE
    )
    unchecked = FrozenList(
        path for path in candidates if path not in checked
    ) + FrozenList(
        normalized(path)
        for path, info in files.items()
        if any(mutant.status == "Pending" for mutant in info.mutants)
    )
    found = FrozenList(
        Finding(path=normalized(path), rule=MUTATION, item=UNNAMED)
        for path, info in files.items()
        if not stryker_tally(
            FrozenList(mutant.status for mutant in info.mutants)
        ).passes()
    )
    entries = audited_entries(MUTATION, exceptions=exceptions)
    return Ok(
        result(stale_exceptions(entries, found=found, unchecked=unchecked))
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


def audited_files(
    definitions: Sequence[Definition], *, exceptions: Exceptions
) -> FrozenList[str]:
    globs = exceptions.paths(MUTATION)
    return FrozenList(
        FrozenOrderedSet(
            definition.path
            for definition in definitions
            if any(
                glob.matches(PurePosixPath(definition.path)) for glob in globs
            )
        )
    )


def holder(
    definitions: Sequence[Definition], *, path: str, line: int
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
    definition: Definition
    tally: Tally
    survivors: FrozenList[values.Finding]

    def passes(self) -> bool:
        return self.tally.passes()

    def failing(self) -> FrozenList[values.Finding]:
        return FrozenList() if self.passes() else self.survivors


def placed_survivor(
    found: values.Finding, *, definition: Definition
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
    file: StrykerFile, *, path: str, definitions: Sequence[Definition]
) -> FrozenList[Placed]:
    return FrozenList(
        Placed(held=held, path=path, mutant=mutant)
        for mutant in file.mutants
        if (
            held := holder(
                definitions, path=path, line=mutant.location.start.line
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
            file, path=relative(root, path=name), definitions=definitions
        )
    )
    return FrozenList(
        FunctionMutants(
            definition=definition,
            tally=stryker_tally(
                FrozenList(
                    each.mutant.status
                    for each in placed
                    if each.held == definition
                )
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
        lines=FrozenList(
            f"{each.definition.scope}: {each.tally.text()}" for each in mutants
        ),
        status=max(status, int(not all(each.passes() for each in mutants))),
        findings=FrozenList(
            found for each in mutants for found in each.failing()
        ),
    )


def credit(
    verdict: Verdict,
    *,
    mutants: Sequence[FunctionMutants],
    audited: Sequence[values.Finding],
) -> Verdict:
    passed = FrozenList(
        each.definition.scope
        for each in mutants
        if each.passes() and not audited
    )
    if isinstance(verdict.status, Failed) and not passed:
        return verdict
    return replace(
        verdict,
        passed=passed,
        owned=FrozenOrderedDict(
            (each.definition.scope, each.failing()) for each in mutants
        ),
    )
