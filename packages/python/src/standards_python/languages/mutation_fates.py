from dataclasses import replace
from enum import Enum, auto
from functools import lru_cache
from itertools import starmap
from json import dumps
from math import ceil
from os import getpid
from pathlib import Path, PurePosixPath
from typing import Final, NotRequired, TypedDict, final
lazy from collections.abc import Iterable, Iterator

from checks.base.mutation import (
    DeferredKeying,
    ImmediateKeying,
    KilledBy,
    MutationSelection,
)
from checks.base.values import ScopeName, relative
from checks.languages.judging import read, texts
from librarian.core.digests import content_digest
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record, stateful
from std.result import Err, Ok, Result, collected
lazy from checks.base.git_index import Snapshot
lazy from checks.base.mutation import (
    Candidate,
    EffectiveCoverage,
    MutationPlan,
    Observation,
    PlanMutations,
)
lazy from checks.base.values import Finding
lazy from checks.plan.declaration import Context, Definition
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.schema import Malformed

from standards_python.languages.mutmut_coverage_runner import MUTMUT
from standards_python.languages.mutmut_killers import killer_filename
from standards_python.rules.mutant_filters import (
    COMPILED_NAME,
    Filtered,
    canonical,
    filtered,
    filtered_codes,
    mutant_functions,
    renamed,
)
from standards_python.rules.mutmut import (
    KILLED_BY_TYPES,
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
FILTERS: Final = FrozenList((
    __file__,
    str(Path(__file__).parent.parent / "rules" / "mutant_filters.py"),
))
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


def execution_settings(snapshot: Snapshot) -> Iterator[tuple[str, str]]:
    project = PurePosixPath(snapshot.prefix)
    return (
        (entry.path.as_posix(), entry.blob)
        for entry in snapshot.worktree
        if (path := entry.path).name in EXECUTION_SETTINGS
        if project.is_relative_to(path.parent)
    )


def execution_stamp(context: Context, *, excluded: Iterable[str]) -> str:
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
    return content_digest(
        dumps((
            "mutation-fates-1",
            read(context.project, path=MUTMUT_VERSION),
            (*settings,),
            (*excluded,),
            (*environment,),
        )).encode()
    )


@final
@record
class ModuleChanges:
    path: PurePosixPath
    by_key: FrozenOrderedDict[str, MutationChange]


@lru_cache(maxsize=REPORT_CACHE_SIZE)
def decoded_changes(path: str, text: str) -> Result[ModuleChanges, Malformed]:
    loaded = (
        json.decode(text) >> as_type[FrozenOrderedDict[str, MutationChange]]
    )
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(ModuleChanges(path=PurePosixPath(path), by_key=loaded.value))


def module_changes(
    project: str, *, modules: Iterable[str]
) -> Result[
    FrozenOrderedDict[PurePosixPath, FrozenOrderedDict[str, MutationChange]],
    Malformed,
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


class MutmutMetadataPayload(TypedDict, extra_items=json.Value):
    exit_code_by_key: FrozenOrderedDict[str, int | None]
    durations_by_key: NotRequired[FrozenOrderedDict[str, float]]


@lru_cache(maxsize=REPORT_CACHE_SIZE)
def decoded_metadata(text: str) -> Result[MutmutMetadata, Malformed]:
    loaded = json.decode(text) >> as_type[MutmutMetadataPayload]
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        MutmutMetadata(
            exit_code_by_key=loaded.value.get("exit_code_by_key"),
            durations_by_key=loaded.value.get(
                "durations_by_key", FrozenOrderedDict[str, float]()
            ),
        )
    )


def module_metadata(
    project: str,
    *,
    modules: Iterable[str],
) -> OrderedMapping[str, Result[MutmutMetadata, Malformed]]:
    return FrozenOrderedDict(
        (path, decoded_metadata(text))
        for path, text in texts(
            project, paths=map(mutant_metadata, modules)
        ).items()
    )


class CoverageProvider(Enum):
    MUTMUT = auto()
    EXTERNAL = auto()


class MembershipStatus(Enum):
    PENDING = auto()
    VERIFIED = auto()


@final
@stateful
class MutationWork:
    candidates: FrozenList[Candidate]
    plan: MutationPlan
    selected: FrozenList[str]
    coverage_provider: CoverageProvider
    membership: MembershipStatus


def relevant_mutants(
    definition: Definition,
    *,
    data: MutmutMetadata,
) -> Iterator[str]:
    prefix = mutant_prefix(definition)
    if prefix is not None:
        yield from (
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
    if recorded is not None:
        keys = FrozenList(identified)
        if all(function_name(key) in recorded for key in keys):
            return effective_mutants(keys, effective=recorded)
    return None


@final
@record
class CoverageMembership:
    native: EffectiveCoverage | None = None
    recorded: EffectiveCoverage | None = None


def mutation_work(
    project: str,
    *,
    definitions: Iterable[Definition],
    plan_mutations: PlanMutations,
    coverage: CoverageMembership,
    execution: str = "",
) -> Result[MutationWork, Malformed]:
    selected = FrozenList(definitions)
    modules = FrozenList(
        FrozenOrderedSet(each.path.as_posix() for each in selected)
    )
    changes = module_changes(project, modules=modules)
    if isinstance(changes, Err):
        return Err(changes.error)
    metadata = module_metadata(project, modules=modules)
    ordered = collected(metadata.values())
    if isinstance(ordered, Err):
        return Err(ordered.error)
    known = FrozenList(
        (each, found.value)
        for each in selected
        if isinstance(
            found := metadata.get(mutant_metadata(each.path.as_posix())), Ok
        )
    )
    identified = FrozenOrderedSet(
        key
        for each, data in known
        for key in relevant_mutants(each, data=data)
        if data.exit_code_by_key.get(key) != KILLED_BY_TYPES
    )
    candidates = FrozenList(
        candidate
        for each in selected
        for candidate in mutation_candidates(
            each,
            changes=changes.value.get(
                PurePosixPath(mutant_changes(each.path.as_posix())),
                FrozenOrderedDict(),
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
            keying=DeferredKeying()
            if external and membership is None
            else ImmediateKeying(),
        )
    )
    return Ok(
        MutationWork(
            candidates=candidates,
            plan=plan,
            selected=FrozenList(
                key for key in identified if key not in plan.kept
            ),
            coverage_provider=CoverageProvider.EXTERNAL
            if external
            else CoverageProvider.MUTMUT,
            membership=MembershipStatus.VERIFIED
            if membership is not None
            else MembershipStatus.PENDING,
        )
    )


def reused(
    metadata: OrderedMapping[str, Result[MutmutMetadata, Malformed]],
    *,
    work: MutationWork | None,
) -> OrderedMapping[str, Result[MutmutMetadata, Malformed]]:
    if work is None:
        return metadata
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
    selected: OrderedSet[str],
    killers: Path,
) -> Iterator[tuple[str, Observation]]:
    return (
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
    definitions: Iterable[Definition],
    selected: OrderedSet[str],
    killers: Path,
) -> OrderedMapping[str, Observation]:
    return FrozenOrderedDict(
        entry
        for each in definitions
        if isinstance(
            report := run.metadata.get(mutant_metadata(each.path.as_posix())),
            Ok,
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
    report = run.metadata.get(mutant_metadata(score.definition.path.as_posix()))
    if not score.passes() or not isinstance(report, Ok):
        return None
    data = report.value
    keys = FrozenList(
        key
        for key in relevant_mutants(score.definition, data=data)
        if data.exit_code_by_key.get(key) != KILLED_BY_TYPES
    )
    if not keys or any(
        key not in data.durations_by_key
        or (work is not None and key in work.plan.kept)
        for key in keys
    ):
        return None
    return ceil(sum(data.durations_by_key.get(key, 0.0) for key in keys))


def measured_scopes(
    scores: Iterable[FunctionScore],
    *,
    run: MutmutRun,
    work: MutationWork | None,
) -> Iterator[tuple[ScopeName, int]]:
    return (
        (each.definition.scope, duration)
        for each in scores
        if (duration := measured_scope(each, run=run, work=work)) is not None
    )


class MutantMeta(TypedDict, extra_items=json.Value):
    exit_code_by_key: FrozenOrderedDict[str, int | None]


@final
@record
class MutantFilterCounts:
    killed_by_types: int = 0
    same_bytecode: int = 0
    remaining: int = 0

    def __add__(self, other: MutantFilterCounts) -> MutantFilterCounts:
        return MutantFilterCounts(
            killed_by_types=self.killed_by_types + other.killed_by_types,
            same_bytecode=self.same_bytecode + other.same_bytecode,
            remaining=self.remaining + other.remaining,
        )

    def text(self) -> str:
        return (
            f"mutants: {self.killed_by_types} killed by types,"
            f" {self.same_bytecode} same bytecode, {self.remaining} to run"
        )


def generated_sources(project: str) -> OrderedSequence[str]:
    return FrozenList(
        relative(str(source), cwd=project)
        for meta in sorted(Path(project, "mutants").rglob("*.py.meta"))
        if (source := meta.with_suffix("")).is_file()
    )


def source_filtered(text: str, *, findings: Iterable[Finding]) -> Filtered:
    functions = mutant_functions(text)
    return filtered(
        functions,
        codes=FrozenOrderedDict(
            (name, canonical(compile(renamed(node), COMPILED_NAME, "exec")))
            for name, node in functions.items()
        ),
        findings=findings,
    )


def filter_source(
    project: str,
    *,
    source: str,
    findings: Iterable[Finding],
) -> Result[MutantFilterCounts, Malformed]:
    path = Path(project, source)
    meta = path.with_name(f"{path.name}.meta")
    loaded = (
        json.decode(meta.read_text(encoding="utf-8")) >> as_type[MutantMeta]
    )
    if isinstance(loaded, Err):
        return Err(loaded.error)
    value = loaded.value
    original = value.get("exit_code_by_key", FrozenOrderedDict())
    found = source_filtered(
        path.read_text(encoding="utf-8"),
        findings=FrozenList(
            each for each in findings if each.path == PurePosixPath(source)
        ),
    )
    codes = filtered_codes(original, found=found)
    temporary = meta.with_suffix(f".meta.{getpid()}.tmp")
    _ = temporary.write_text(
        dumps(
            FrozenOrderedDict((
                *value.items(),
                ("exit_code_by_key", codes),
            )),
            default=dict,
        ),
        encoding="utf-8",
    )
    _ = temporary.replace(meta)
    killed = sum(code == KILLED_BY_TYPES for code in codes.values())
    return Ok(
        MutantFilterCounts(
            killed_by_types=killed,
            same_bytecode=len(original) - len(codes),
            remaining=len(codes) - killed,
        )
    )


def filter_generated(
    project: str,
    *,
    findings: Iterable[Finding],
) -> Result[MutantFilterCounts, Malformed]:
    diagnostics = FrozenList(findings)
    counted = collected(
        filter_source(project, source=source, findings=diagnostics)
        for source in generated_sources(project)
    )
    if isinstance(counted, Err):
        return Err(counted.error)
    return Ok(sum(counted.value, MutantFilterCounts()))
