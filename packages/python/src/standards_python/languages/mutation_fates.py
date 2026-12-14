from dataclasses import replace
from functools import lru_cache
from itertools import starmap
from math import ceil
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from checks.base.mutation import KilledBy
from checks.languages.judging import read, texts
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.decode import decoded_json
from std.record import record
from std.result import Err, Ok, Result, collected
lazy from checks.base.mutation import MutationPlan, Observation, PlanMutations
lazy from checks.plan.declaration import Definition
lazy from std.schema import Malformed

from standards_python.languages.lexing import reworded_keys
from standards_python.languages.mutmut_coverage_runner import MUTMUT
from standards_python.languages.mutmut_killers import killer_filename
from standards_python.rules.mutmut import (
    MutmutMetadata,
    MutmutResult,
    MutmutRun,
    mutant_diffs,
    mutant_finding,
    mutant_metadata,
    mutant_prefix,
    mutation_candidates,
)
lazy from standards_python.rules.mutmut import FunctionScore

PREPARE: Final = str(Path(__file__).with_name("mutmut_prepare.py"))
KILLERS: Final = str(Path(__file__).with_name("mutmut_killers.py"))
KILLERS_DIR: Final = "CHECKS_MUTMUT_KILLERS"
MUTMUT_VERSION: Final = "mutants/checks-mutmut-version"
REPORT_CACHE_SIZE: Final = 16


@final
@record
class MutationDiffs:
    by_path: FrozenOrderedDict[str, Mapping[str, str]]
    reworded: FrozenOrderedSet[str]


@final
@record
class ModuleDiffs:
    path: str
    by_key: FrozenOrderedDict[str, str]
    reworded: FrozenOrderedSet[str]


@lru_cache(maxsize=REPORT_CACHE_SIZE)
def decoded_diffs(path: str, text: str) -> Result[ModuleDiffs, Malformed]:
    loaded = decoded_json(text, schema=Mapping[str, str])
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        ModuleDiffs(
            path=path,
            by_key=FrozenOrderedDict(loaded.value),
            reworded=reworded_keys(loaded.value),
        )
    )


def module_diffs(
    project: str, *, modules: Sequence[str]
) -> Result[MutationDiffs, Malformed]:
    diffs = texts(project, paths=map(mutant_diffs, modules))
    loaded = collected(starmap(decoded_diffs, diffs.items()))
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        MutationDiffs(
            by_path=FrozenOrderedDict(
                (each.path, each.by_key) for each in loaded.value
            ),
            reworded=FrozenOrderedSet(
                key for each in loaded.value for key in each.reworded
            ),
        )
    )


@lru_cache(maxsize=REPORT_CACHE_SIZE)
def decoded_metadata(text: str) -> Result[MutmutMetadata, Malformed]:
    loaded = decoded_json(text, schema=MutmutMetadata)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        MutmutMetadata(
            exit_code_by_key=FrozenOrderedDict(loaded.value.exit_code_by_key),
            source_span_by_key=FrozenOrderedDict(
                loaded.value.source_span_by_key
            ),
            durations_by_key=FrozenOrderedDict(loaded.value.durations_by_key),
        )
    )


def module_metadata(
    project: str,
    *,
    modules: Sequence[str],
) -> FrozenOrderedDict[str, Result[MutmutMetadata, Malformed]]:
    return FrozenOrderedDict(
        (path, decoded_metadata(text))
        for path, text in texts(
            project, paths=map(mutant_metadata, modules)
        ).items()
    )


@final
@record
class MutationWork:
    plan: MutationPlan
    selected: FrozenList[str]
    external_coverage: bool


def relevant_mutants(
    definition: Definition,
    *,
    data: MutmutMetadata,
    reworded: FrozenOrderedSet[str],
) -> FrozenList[str]:
    prefix = mutant_prefix(definition)
    return FrozenList(
        key
        for key in data.exit_code_by_key
        if prefix is not None and key.startswith(prefix) and key not in reworded
    )


def mutation_work(
    project: str,
    *,
    definitions: Sequence[Definition],
    plan_mutations: PlanMutations,
) -> Result[MutationWork, Malformed]:
    modules = FrozenList(FrozenOrderedSet(each.path for each in definitions))
    diffs = module_diffs(project, modules=modules)
    if isinstance(diffs, Err):
        return Err(diffs.error)
    meta = module_metadata(project, modules=modules)
    ordered = collected(
        found
        for each in definitions
        if (found := meta.get(mutant_metadata(each.path))) is not None
    )
    if isinstance(ordered, Err):
        return Err(ordered.error)
    sources = texts(project, paths=modules)
    known = FrozenList(
        (each, found.value)
        for each in definitions
        if isinstance(found := meta.get(mutant_metadata(each.path)), Ok)
    )
    plan = plan_mutations(
        FrozenList(
            candidate
            for each, data in known
            for candidate in mutation_candidates(
                each,
                metadata=data,
                text=sources.get(each.path, ""),
                diffs=diffs.value.by_path.get(
                    mutant_diffs(each.path), FrozenOrderedDict()
                ),
            )
            if candidate.key not in diffs.value.reworded
        )
    )
    supported = read(project, path=MUTMUT_VERSION) == MUTMUT
    keep = FrozenOrderedDict(
        (key, fate)
        for key, fate in plan.kept.items()
        if fate == "killed" or (supported and key in plan.coverage)
    )
    selected = FrozenList(
        key
        for each, data in known
        for key in relevant_mutants(
            each, data=data, reworded=diffs.value.reworded
        )
        if key not in keep
    )
    return Ok(
        MutationWork(
            plan=replace(plan, kept=keep),
            selected=selected,
            external_coverage=supported
            and all(key in plan.coverage for key in selected),
        )
    )


def reused(
    metadata: Mapping[str, Result[MutmutMetadata, Malformed]],
    *,
    work: MutationWork | None,
) -> FrozenOrderedDict[str, Result[MutmutMetadata, Malformed]]:
    if work is None:
        return FrozenOrderedDict(metadata)
    return FrozenOrderedDict(
        (
            path,
            Ok(
                replace(
                    result.value,
                    exit_code_by_key=FrozenOrderedDict(
                        (
                            key,
                            code
                            if (kept := work.plan.kept.get(key)) is None
                            else int(kept == "killed"),
                        )
                        for key, code in result.value.exit_code_by_key.items()
                    ),
                )
            )
            if isinstance(result, Ok)
            else result,
        )
        for path, result in metadata.items()
    )


def mutation_observations(
    run: MutmutRun,
    *,
    definitions: Sequence[Definition],
    selected: FrozenOrderedSet[str],
    killers: Path,
    external_coverage: bool,
) -> FrozenOrderedDict[str, Observation]:
    return FrozenOrderedDict(
        (key, found)
        for each in definitions
        if isinstance(
            report := run.metadata.get(mutant_metadata(each.path)), Ok
        )
        for key in relevant_mutants(
            each, data=report.value, reworded=run.reworded
        )
        if key in selected
        if (
            found := mutation_observation(
                key,
                code=report.value.exit_code_by_key[key],
                definition=each,
                killers=killers,
            )
        )
        is not None
        if external_coverage or isinstance(found, KilledBy)
    )


def mutation_observation(
    key: str,
    *,
    code: int | None,
    definition: Definition,
    killers: Path,
) -> Observation | None:
    match code:
        case 0:
            return mutant_finding(
                MutmutResult(key=key, status="survived"), definition=definition
            )
        case 1 | 3:
            marker = killers / killer_filename(key)
            return (
                KilledBy(test=marker.read_text(encoding="utf-8"))
                if marker.is_file()
                else None
            )
        case _:
            return None


def measured_scopes(
    scores: Sequence[FunctionScore],
    *,
    run: MutmutRun,
    work: MutationWork | None,
) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict(
        (
            each.definition.scope,
            ceil(
                sum(
                    duration
                    for key, duration in report.value.durations_by_key.items()
                    if key.startswith(prefix)
                    and (work is None or key not in work.plan.kept)
                )
            ),
        )
        for each in scores
        if each.passes()
        if (prefix := mutant_prefix(each.definition)) is not None
        if isinstance(
            report := run.metadata.get(mutant_metadata(each.definition.path)),
            Ok,
        )
        if report.value.durations_by_key
    )
