from dataclasses import field, replace
from pathlib import PurePosixPath
from typing import Literal, final
lazy from collections.abc import Mapping, Sequence

from checks.base import values
from checks.base.exceptions import MUTATION, Exceptions
from checks.base.items import UNNAMED
from checks.base.stale import Finding, stale_exceptions
from checks.base.values import Failed, Outcome, Verdict, matches, normalized
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.mutation import Tally

from standards_typescript.rules.catalog import TYPESCRIPT_CODE
from standards_typescript.rules.layering import Layer, Mapped, alternatives
from standards_typescript.rules.reports import stryker_tally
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


def skipped(
    sources: Sequence[str], *, selected: Sequence[str]
) -> FrozenList[str]:
    if not selected:
        return FrozenList()
    return FrozenList(path for path in sources if path not in selected)


def scored(
    scores: Mapping[str, Tally],
    *,
    survivors: Sequence[values.Finding],
    status: int,
) -> Outcome:
    return Outcome(
        lines=FrozenList(
            f"{path}: {tally.text()}" for path, tally in scores.items()
        ),
        status=max(
            status, int(not all(tally.passes() for tally in scores.values()))
        ),
        findings=FrozenList(survivors),
    )


def credited(
    scores: Mapping[str, Tally],
    *,
    findings: Sequence[values.Finding],
    selected: Sequence[str],
) -> FrozenList[str]:
    failing = FrozenOrderedSet((
        *(path for path, tally in scores.items() if not tally.passes()),
        *(str(finding.path) for finding in findings),
    ))
    if not failing or not failing <= FrozenOrderedSet(selected):
        return FrozenList()
    return FrozenList(path for path in selected if path not in failing)


def credit(
    verdict: Verdict,
    *,
    scores: Mapping[str, Tally],
    found: Sequence[values.Finding],
    audited: Sequence[values.Finding],
    selected: Sequence[str],
) -> Verdict:
    passed = credited(scores, findings=audited, selected=selected)
    if isinstance(verdict.status, Failed) and not passed:
        return verdict
    return replace(
        verdict, passed=passed, owned=owned(found, selected=selected)
    )


def owned(
    findings: Sequence[values.Finding], *, selected: Sequence[str]
) -> FrozenOrderedDict[str, FrozenList[values.Finding]]:
    return FrozenOrderedDict(
        (
            path,
            FrozenList(
                found for found in findings if found.path == PurePosixPath(path)
            ),
        )
        for path in selected
    )
