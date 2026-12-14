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

from standards_python.languages.mutmut_coverage_runner import MUTMUT
from standards_python.languages.mutmut_killers import killer_filename
from standards_python.rules.mutmut import (
    NUMBERED,
    MutationChange,
    MutmutMetadata,
    MutmutResult,
    MutmutRun,
    mutant_changes,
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
class ModuleChanges:
    path: str
    by_key: FrozenOrderedDict[str, MutationChange]


@lru_cache(maxsize=REPORT_CACHE_SIZE)
def decoded_changes(path: str, text: str) -> Result[ModuleChanges, Malformed]:
    loaded = decoded_json(text, schema=Mapping[str, MutationChange])
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(ModuleChanges(path=path, by_key=FrozenOrderedDict(loaded.value)))


def module_changes(
    project: str, *, modules: Sequence[str]
) -> Result[
    FrozenOrderedDict[str, FrozenOrderedDict[str, MutationChange]], Malformed
]:
    changes = texts(project, paths=map(mutant_changes, modules))
    loaded = collected(starmap(decoded_changes, changes.items()))
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        FrozenOrderedDict((each.path, each.by_key) for each in loaded.value)
    )


def mutations_prepared(project: str) -> bool:
    return Path(project, MUTMUT_VERSION).is_file()


@lru_cache(maxsize=REPORT_CACHE_SIZE)
def decoded_metadata(text: str) -> Result[MutmutMetadata, Malformed]:
    loaded = decoded_json(text, schema=MutmutMetadata)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        MutmutMetadata(
            exit_code_by_key=FrozenOrderedDict(loaded.value.exit_code_by_key),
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
) -> FrozenList[str]:
    prefix = mutant_prefix(definition)
    if prefix is None:
        return FrozenList()
    return FrozenList(
        key for key in data.exit_code_by_key if key.startswith(prefix)
    )


def function_name(key: str) -> str:
    function, _, _ = key.rpartition(NUMBERED)
    return function


def effective_mutants(
    identified: Iterable[str], *, effective: EffectiveCoverage | None
) -> EffectiveCoverage | None:
    return (
        FrozenOrderedDict(
            (key, effective.get(function_name(key), FrozenList()))
            for key in identified
        )
        if effective is not None
        else None
    )


def verified_membership(
    identified: Iterable[str],
    *,
    native: EffectiveCoverage | None,
    recorded: EffectiveCoverage | None,
) -> EffectiveCoverage | None:
    if native is not None:
        return effective_mutants(identified, effective=native)
    if recorded is not None and all(
        function_name(key) in recorded for key in identified
    ):
        return effective_mutants(identified, effective=recorded)
    return None


@final
@record
class CoverageMembership:
    native: EffectiveCoverage | None = None
    recorded: EffectiveCoverage | None = None


def mutation_work(
    project: str,
    *,
    definitions: Sequence[Definition],
    plan_mutations: PlanMutations,
    coverage: CoverageMembership,
    execution: str = "",
) -> Result[MutationWork, Malformed]:
    modules = FrozenList(FrozenOrderedSet(each.path for each in definitions))
    changes = module_changes(project, modules=modules)
    if isinstance(changes, Err):
        return Err(changes.error)
    metadata = module_metadata(project, modules=modules)
    ordered = collected(metadata.values())
    if isinstance(ordered, Err):
        return Err(ordered.error)
    known = FrozenList(
        (each, found.value)
        for each in definitions
        if isinstance(found := metadata.get(mutant_metadata(each.path)), Ok)
    )
    identified = FrozenOrderedSet(
        key for each, data in known for key in relevant_mutants(each, data=data)
    )
    candidates = FrozenList(
        candidate
        for each in definitions
        for candidate in mutation_candidates(
            each,
            changes=changes.value.get(
                mutant_changes(each.path), FrozenOrderedDict()
            ),
        )
        if candidate.key in identified
    )
    external = read(project, path=MUTMUT_VERSION) == MUTMUT
    membership = verified_membership(
        identified, native=coverage.native, recorded=coverage.recorded
    )
    plan = plan_mutations(
        MutationSelection(
            candidates=candidates,
            effective=membership,
            execution=execution,
            defer_keys=external and membership is None,
        )
    )
    return Ok(
        MutationWork(
            candidates=candidates,
            plan=plan,
            selected=FrozenList(
                key for key in identified if key not in plan.kept
            ),
            external_coverage=external,
            has_membership=membership is not None,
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
    selected: Container[str],
    killers: Path,
) -> FrozenList[tuple[str, Observation]]:
    return FrozenList(
        (key, found)
        for key in relevant_mutants(definition, data=data)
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
    if (
        not score.passes()
        or prefix is None
        or not isinstance(report, Ok)
        or not report.value.durations_by_key
    ):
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
