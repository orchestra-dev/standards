from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from itertools import starmap
from json import dumps
from math import ceil
from pathlib import Path, PurePosixPath
from typing import Final, final
lazy from collections.abc import Container, Iterable, Mapping, Sequence

from checks.base.mutation import KilledBy, MutationSelection
from checks.languages.judging import read, texts
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.decode import decoded_json
from std.record import record
from std.result import Err, Ok, Result, collected
lazy from checks.base.git_index import Snapshot
lazy from checks.base.mutation import (
    Candidate,
    EffectiveCoverage,
    MutationPlan,
    Observation,
    PlanMutations,
)
lazy from checks.plan.declaration import Context, Definition
lazy from std.schema import Malformed

from standards_python.languages.lexing import reworded_keys
from standards_python.languages.mutmut_coverage_runner import MUTMUT
from standards_python.languages.mutmut_killers import killer_filename
from standards_python.rules.mutmut import (
    NUMBERED,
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


EXECUTION_SETTINGS: Final = FrozenOrderedSet((
    "pyproject.toml",
    "uv.lock",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    ".python-version",
))


def execution_settings(snapshot: Snapshot) -> FrozenList[tuple[str, str]]:
    project = PurePosixPath(snapshot.prefix)
    return FrozenList(
        (entry.path, entry.blob)
        for entry in snapshot.worktree
        if (path := PurePosixPath(entry.path)).name in EXECUTION_SETTINGS
        if project.is_relative_to(path.parent)
    )


def execution_stamp(context: Context, *, excluded: Sequence[str]) -> str:
    settings = (
        execution_settings(taken.value)
        if isinstance(taken := context.snapshot, Ok)
        else ()
    )
    environment = FrozenList(
        (name, value)
        for name, value in sorted(context.environment.items())
        if name not in {"TMPDIR", "TMP", "TEMP"}
    )
    return sha256(
        dumps((
            "mutation-fates-1",
            read(context.project, path=MUTMUT_VERSION),
            (*settings,),
            (*excluded,),
            (*environment,),
        )).encode()
    ).hexdigest()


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


def current_diffs(project: str, *, source: str) -> bool:
    report = Path(project, mutant_diffs(source))
    generated = Path(project, "mutants", source)
    return report.is_file() and (
        not generated.is_file()
        or report.stat().st_mtime_ns >= generated.stat().st_mtime_ns
    )


def mutations_prepared(project: str, *, modules: Iterable[str]) -> bool:
    return Path(project, MUTMUT_VERSION).is_file() and all(
        current_diffs(project, source=path) for path in modules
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
    candidates: FrozenList[Candidate]
    plan: MutationPlan
    selected: FrozenList[str]
    external_coverage: bool
    has_membership: bool


def relevant_mutants(
    definition: Definition,
    *,
    data: MutmutMetadata,
    reworded: Container[str],
) -> FrozenList[str]:
    prefix = mutant_prefix(definition)
    if prefix is None:
        return FrozenList()
    return FrozenList(
        key
        for key in data.exit_code_by_key
        if key.startswith(prefix) and key not in reworded
    )


def function_selectors(
    key: str, *, effective: EffectiveCoverage
) -> Sequence[str]:
    function, _, _ = key.rpartition(NUMBERED)
    return effective.get(function, FrozenList())


def effective_mutants(
    identified: Iterable[str], *, effective: EffectiveCoverage | None
) -> EffectiveCoverage | None:
    return (
        FrozenOrderedDict(
            (key, function_selectors(key, effective=effective))
            for key in identified
        )
        if effective is not None
        else None
    )


def mutation_work(
    project: str,
    *,
    definitions: Sequence[Definition],
    plan_mutations: PlanMutations,
    effective: EffectiveCoverage | None = None,
    execution: str = "",
) -> Result[MutationWork, Malformed]:
    modules = FrozenList(FrozenOrderedSet(each.path for each in definitions))
    diffs = module_diffs(project, modules=modules)
    if isinstance(diffs, Err):
        return Err(diffs.error)
    metadata = module_metadata(project, modules=modules)
    ordered = collected(metadata.values())
    if isinstance(ordered, Err):
        return Err(ordered.error)
    sources = texts(project, paths=modules)
    known = FrozenList(
        (each, found.value)
        for each in definitions
        if isinstance(found := metadata.get(mutant_metadata(each.path)), Ok)
    )
    identified = FrozenOrderedSet(
        key
        for each, data in known
        for key in relevant_mutants(
            each, data=data, reworded=diffs.value.reworded
        )
    )
    candidates = FrozenList(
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
        if candidate.key in identified
    )
    plan = plan_mutations(
        MutationSelection(
            candidates=candidates,
            effective=effective_mutants(identified, effective=effective),
            execution=execution,
        )
    )
    return Ok(
        MutationWork(
            candidates=candidates,
            plan=plan,
            selected=FrozenList(
                key for key in identified if key not in plan.kept
            ),
            external_coverage=read(project, path=MUTMUT_VERSION) == MUTMUT,
            has_membership=effective is not None,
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
                            int(kept == "killed")
                            if (kept := work.plan.kept.get(key)) is not None
                            else code,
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


def observations_of(
    definition: Definition,
    *,
    data: MutmutMetadata,
    reworded: Container[str],
    selected: Container[str],
    killers: Path,
) -> FrozenList[tuple[str, Observation]]:
    return FrozenList(
        (key, found)
        for key in relevant_mutants(definition, data=data, reworded=reworded)
        if key in selected
        if (
            found := mutation_observation(
                key,
                code=data.exit_code_by_key.get(key),
                definition=definition,
                killers=killers,
            )
        )
        is not None
    )


def mutation_observations(
    run: MutmutRun,
    *,
    definitions: Sequence[Definition],
    selected: Container[str],
    killers: Path,
) -> FrozenOrderedDict[str, Observation]:
    return FrozenOrderedDict(
        entry
        for each in definitions
        if isinstance(
            report := run.metadata.get(mutant_metadata(each.path)), Ok
        )
        for entry in observations_of(
            each,
            data=report.value,
            reworded=run.reworded,
            selected=selected,
            killers=killers,
        )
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
        case 1:
            marker = killers / killer_filename(key)
            return (
                KilledBy(test=marker.read_text(encoding="utf-8"))
                if marker.is_file()
                else None
            )
        case _:
            return None


def measured_scope(
    score: FunctionScore,
    *,
    run: MutmutRun,
    work: MutationWork | None,
) -> int | None:
    prefix = mutant_prefix(score.definition)
    report = run.metadata.get(mutant_metadata(score.definition.path))
    if not score.passes() or prefix is None or not isinstance(report, Ok):
        return None
    if not report.value.durations_by_key:
        return None
    return ceil(
        sum(
            duration
            for key, duration in report.value.durations_by_key.items()
            if key.startswith(prefix)
            and (work is None or key not in work.plan.kept)
        )
    )


def measured_scopes(
    scores: Sequence[FunctionScore],
    *,
    run: MutmutRun,
    work: MutationWork | None,
) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict(
        (each.definition.scope, duration)
        for each in scores
        if (duration := measured_scope(each, run=run, work=work)) is not None
    )
