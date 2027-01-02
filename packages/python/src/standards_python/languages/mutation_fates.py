from enum import Enum, auto
from functools import lru_cache, partial
from itertools import starmap
from json import dumps
from math import ceil
from operator import add
from os import getpid
from pathlib import Path, PurePosixPath
from typing import Final, Never, NotRequired, TypedDict, final
lazy from collections.abc import Iterable, Iterator

import std.files
import std.result
from checks.base.mutation import (
    DeferredKeying,
    ImmediateKeying,
    KilledBy,
    MutationSelection,
)
from checks.languages.judging import readable, readable_texts
from librarian.core.digests import content_digest
from librarian.core.verification import ScopeName
from std import blocking
from std.codec import Json, JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import fold
from std.effect import catching, effect, settled
from std.files import files_under
from std.record import amend, record, stateful, to
from std.result import Ok, Result, Steps, collected, do, raised, value
from std.stream import kept, streamed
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
lazy from std.collections import OrderedMapping
lazy from std.effect import Effect
lazy from std.schema import Malformed

from standards_python.languages.files import (
    regular,
    source_text,
)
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
lazy from standards_python.rules.mutant_filters import Compiled, Function
lazy from standards_python.rules.mutmut import FunctionScore

PREPARE: Final = Path(__file__).with_name("mutmut_prepare.py")
KILLERS: Final = Path(__file__).with_name("mutmut_killers.py")
FILTERS: Final = FrozenList(
    Path(__file__), Path(__file__).parent.parent / "rules" / "mutant_filters.py"
)
KILLERS_DIR: Final = "CHECKS_MUTMUT_KILLERS"
MUTATION_WORKSPACE: Final = "CHECKS_MUTMUT_WORKSPACE"
MUTMUT_VERSION: Final = PurePosixPath("mutants/checks-mutmut-version")
REPORT_CACHE_SIZE: Final = 16


EXECUTION_SETTINGS: Final = FrozenOrderedSet(
    "pyproject.toml",
    "uv.lock",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    ".python-version",
)


def execution_settings(snapshot: Snapshot) -> Iterator[tuple[str, str]]:
    project = PurePosixPath(snapshot.prefix)
    return (
        (entry.path.as_posix(), entry.blob)
        for entry in snapshot.worktree
        if (path := entry.path).name in EXECUTION_SETTINGS
        if project.is_relative_to(path.parent)
    )


@do
def execution_stamp(
    context: Context,
    *,
    artifacts: Path,
    excluded: Iterable[str],
) -> Steps[str, Malformed]:
    version = yield from readable(artifacts, path=MUTMUT_VERSION)
    settings = (
        execution_settings(taken.value)
        if isinstance(taken := context.snapshot, Ok)
        else ()
    )
    environment = FrozenList.of(
        (name, value)
        for name, value in sorted(context.environment.items())
        if name not in {"TMPDIR", "TMP", "TEMP"}
    )
    return content_digest(
        dumps((
            "mutation-fates-2",
            version,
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
@do
def decoded_changes(
    path: PurePosixPath,
    text: str,
) -> Steps[ModuleChanges, Malformed]:
    changes = yield from (
        Json(FrozenOrderedDict[str, MutationChange]).parse(text)
    )
    return ModuleChanges(path=path, by_key=changes)


@final
@record
class MutationDecodeFailure:
    error: Malformed


def decode_failed(error: Malformed) -> MutationDecodeFailure:
    return MutationDecodeFailure(error=error)


@do
def module_changes(
    project: Path,
    *,
    modules: Iterable[PurePosixPath],
) -> Steps[
    FrozenOrderedDict[PurePosixPath, FrozenOrderedDict[str, MutationChange]],
    Malformed | MutationDecodeFailure,
]:
    changes = yield from readable_texts(
        project, paths=map(mutant_changes, modules)
    )
    decoded = starmap(decoded_changes, changes.items())
    loaded = yield from collected(decoded).failing_as(decode_failed)
    return FrozenOrderedDict.of_pairs(
        (each.path, each.by_key) for each in loaded
    )


class MutmutMetadataPayload(TypedDict, extra_items=JsonValue):
    exit_code_by_key: FrozenOrderedDict[str, int | None]
    durations_by_key: NotRequired[FrozenOrderedDict[str, float]]


@lru_cache(maxsize=REPORT_CACHE_SIZE)
@std.result.do
def decoded_metadata(text: str) -> std.result.Steps[MutmutMetadata, Malformed]:
    def metadata(loaded: MutmutMetadataPayload) -> MutmutMetadata:
        return MutmutMetadata(
            exit_code_by_key=loaded.get("exit_code_by_key"),
            durations_by_key=loaded.get(
                "durations_by_key", FrozenOrderedDict[str, float]()
            ),
        )

    fields = yield from Json(MutmutMetadataPayload).parse(text)
    return metadata(fields)


@do
def module_metadata(
    project: Path,
    *,
    modules: Iterable[PurePosixPath],
) -> Steps[
    OrderedMapping[PurePosixPath, Result[MutmutMetadata, Malformed]], Malformed
]:
    sources = yield from readable_texts(
        project, paths=map(mutant_metadata, modules)
    )
    return FrozenOrderedDict.of_pairs(
        (path, decoded_metadata(text)) for path, text in sources.items()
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
    identified: Iterable[str],
    *,
    effective: EffectiveCoverage | None,
) -> EffectiveCoverage | None:
    return (
        FrozenOrderedDict.of_pairs(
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
        keys = FrozenList.of(identified)
        if all(function_name(key) in recorded for key in keys):
            return effective_mutants(keys, effective=recorded)
    return None


@final
@record
class CoverageMembership:
    native: EffectiveCoverage | None = None
    recorded: EffectiveCoverage | None = None


def with_metadata(
    definitions: Iterable[Definition],
    *,
    metadata: OrderedMapping[PurePosixPath, Result[MutmutMetadata, Malformed]],
) -> Iterator[tuple[Definition, MutmutMetadata]]:
    for definition in definitions:
        match metadata.get(mutant_metadata(definition.path)):
            case Ok(report):
                yield definition, report
            case _:
                pass


@do
def mutation_work(
    project: Path,
    *,
    definitions: Iterable[Definition],
    plan_mutations: PlanMutations,
    coverage: CoverageMembership,
    execution: str = "",
) -> Steps[MutationWork, Malformed | MutationDecodeFailure]:
    selected = FrozenList.of(definitions)
    modules = FrozenOrderedSet.of(each.path for each in selected)
    changes = yield from module_changes(project, modules=modules)
    metadata = yield from module_metadata(project, modules=modules)
    _ = yield from collected(metadata.values()).failing_as(decode_failed)
    known = with_metadata(selected, metadata=metadata)
    identified = FrozenOrderedSet.of(
        key
        for each, data in known
        for key in relevant_mutants(each, data=data)
        if data.exit_code_by_key.get(key) != KILLED_BY_TYPES
    )

    def changed(definition: Definition) -> Iterator[Candidate]:
        path = mutant_changes(definition.path)
        declared = changes.get(path, FrozenOrderedDict[str, MutationChange]())
        return mutation_candidates(definition, changes=declared)

    candidates = FrozenList.of(
        candidate
        for each in selected
        for candidate in changed(each)
        if candidate.key in identified
    )
    version = yield from readable(project, path=MUTMUT_VERSION)
    external = version == MUTMUT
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
    return MutationWork(
        candidates=candidates,
        plan=plan,
        selected=FrozenList.of(
            key for key in identified if key not in plan.kept
        ),
        coverage_provider=CoverageProvider.EXTERNAL
        if external
        else CoverageProvider.MUTMUT,
        membership=MembershipStatus.VERIFIED
        if membership is not None
        else MembershipStatus.PENDING,
    )


def reused(
    metadata: OrderedMapping[PurePosixPath, Result[MutmutMetadata, Malformed]],
    *,
    work: MutationWork | None,
) -> OrderedMapping[PurePosixPath, Result[MutmutMetadata, Malformed]]:
    if work is None:
        return metadata
    kept = work.plan.kept

    @do
    def reuse(
        result: Result[MutmutMetadata, Malformed],
    ) -> Steps[MutmutMetadata, Malformed]:
        report = yield from result
        codes = FrozenOrderedDict.of_pairs(
            (
                key,
                int(status == "killed")
                if (status := kept.get(key)) is not None
                else code,
            )
            for key, code in report.exit_code_by_key.items()
        )
        return amend(report, to(MutmutMetadata, exit_code_by_key=codes))

    return FrozenOrderedDict.of_pairs(
        (path, reuse(result)) for path, result in metadata.items()
    )


@blocking.step
@do
def reusable_metadata(
    project: Path,
    *,
    modules: Iterable[PurePosixPath],
    work: MutationWork | None,
) -> Steps[
    OrderedMapping[PurePosixPath, Result[MutmutMetadata, Malformed]], Malformed
]:
    found = yield from module_metadata(project, modules=modules)
    return reused(found, work=work)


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
    return FrozenOrderedDict.of_pairs(
        entry
        for each, report in with_metadata(definitions, metadata=run.metadata)
        for entry in observations_of(
            each,
            data=report,
            selected=selected,
            killers=killers,
        )
    )


@blocking.step
def observed(
    run: MutmutRun,
    *,
    definitions: Iterable[Definition],
    selected: OrderedSet[str],
    killers: Path,
    plan: MutationPlan,
) -> None:
    plan.observe(
        mutation_observations(
            run,
            definitions=definitions,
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
    report = run.metadata.get(mutant_metadata(score.definition.path))
    if not score.passes():
        return None
    match report:
        case Ok(data):
            pass
        case _:
            return None
    kept = (
        FrozenOrderedSet.of(work.plan.kept)
        if work is not None
        else FrozenOrderedSet[str]()
    )
    keys = FrozenList.of(
        key
        for key in relevant_mutants(score.definition, data=data)
        if data.exit_code_by_key.get(key) != KILLED_BY_TYPES
        if key not in kept
    )
    if not keys:
        return 0 if work is not None else None
    if any(key not in data.durations_by_key for key in keys):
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


class MutantMeta(TypedDict, extra_items=JsonValue):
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


@effect
async def generated_source(
    source: Path,
    *,
    project: Path,
) -> Result[PurePosixPath | None, Never]:
    if value(await regular(source)):
        relative = PurePosixPath(source.relative_to(project))
        return Ok(relative)
    return Ok(None)


def is_metadata(path: Path) -> bool:
    return path.name.endswith(".py.meta")


@catching(OSError)
async def scanned_sources(project: Path) -> OrderedSequence[PurePosixPath]:
    metadata = (
        files_under(project / "mutants") >> kept(is_metadata) ^ FrozenList
    )
    paths = raised(
        await (metadata.on(FileNotFoundError) | Ok(FrozenList[Path]()))
    )
    sources = FrozenList.of(meta.with_suffix("") for meta in sorted(paths))
    found = streamed(sources) >> partial(generated_source, project=project)
    regular_sources = value(await (found ^ FrozenList))
    return FrozenList.of(
        source for source in regular_sources if source is not None
    )


def compiled_mutant(function: Function) -> Compiled:
    code = compile(renamed(function), COMPILED_NAME, "exec")
    return canonical(code)


def source_filtered(text: str, *, findings: Iterable[Finding]) -> Filtered:
    functions = mutant_functions(text)
    return filtered(
        functions,
        codes=FrozenOrderedDict.of_pairs(
            (name, compiled_mutant(node)) for name, node in functions.items()
        ),
        findings=findings,
    )


def read_mutant(path: Path) -> Effect[str, OSError]:
    return path >> std.files.read >> source_text


@effect
async def filtered_source(
    source: PurePosixPath,
    *,
    project: Path,
    findings: Iterable[Finding],
) -> Result[MutantFilterCounts, Malformed]:
    path = project / source
    meta = path.with_name(f"{path.name}.meta")
    raw = raised(await read_mutant(meta))
    metadata = Json(MutantMeta).parse(raw)
    return await (
        settled(metadata)
        >> partial(
            filter_codes_in,
            source=source,
            path=path,
            meta=meta,
            findings=findings,
        )
    )


@effect
async def filter_codes_in(
    metadata: MutantMeta,
    *,
    source: PurePosixPath,
    path: Path,
    meta: Path,
    findings: Iterable[Finding],
) -> Result[MutantFilterCounts, Malformed]:
    original = metadata.get("exit_code_by_key", FrozenOrderedDict())
    text = raised(await read_mutant(path))
    found = source_filtered(
        text,
        findings=FrozenList.of(
            each for each in findings if each.path == source
        ),
    )
    codes = filtered_codes(original, found=found)
    temporary = meta.with_suffix(f".meta.{getpid()}.tmp")
    rendered = dumps(
        FrozenOrderedDict(*metadata.items(), ("exit_code_by_key", codes)),
        default=dict,
    )
    _ = raised(await (rendered.encode("utf-8") >> std.files.File(temporary)))
    _ = await std.files.renamed(temporary, to=meta)
    killed = sum(code == KILLED_BY_TYPES for code in codes.values())
    return Ok(
        MutantFilterCounts(
            killed_by_types=killed,
            same_bytecode=len(original) - len(codes),
            remaining=len(codes) - killed,
        )
    )


@effect
async def filtered_sources(
    project: Path,
    *,
    findings: Iterable[Finding],
) -> Result[MutantFilterCounts, Malformed]:
    diagnostics = FrozenList.of(findings)
    sources = raised(await scanned_sources(project))
    counts = streamed(sources) >> partial(
        filtered_source, project=project, findings=diagnostics
    )
    return await (counts ^ fold(MutantFilterCounts, step=add))
