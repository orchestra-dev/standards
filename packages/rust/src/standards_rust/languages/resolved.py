from enum import Enum
from functools import partial
from glob import glob
from hashlib import sha256
from importlib.resources import as_file, files
from pathlib import Path, PurePosixPath
from typing import (
    Final,
    Literal,
    NamedTuple,
    Never,
    NewType,
    NotRequired,
    TypedDict,
    assert_never,
    final,
)
lazy from collections.abc import Iterable, Iterator

import std.effect
import std.files
import std.result
from checks.base.values import Failed, Outcome, Reason, Verdict
from checks.languages.judging import (
    decoded_text,
    exceptions_at,
    undecoded,
    utf8,
    verdict_logged,
)
from checks.plan.declaration import Context, Finished
from checks.runtime.adapters import scratch_directory
from checks.runtime.process import invoked, kept
from checks.runtime.runner import log_of
from std import blocking
from std.codec import Json, JsonValue, Tags
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import grouped, tallied
from std.effect import Effect, Scope, Tracer, TracerPort
from std.files import FileKind, file_kind
from std.record import stateful
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
from std.stream import each

from standards_rust.rules.resolved import (
    CHECK,
    RULES,
    Diagnostic,
    Report,
    Site,
    SourceProof,
    Target,
    TargetKind,
    findings,
    outcome,
    uncovered,
)

SHARED_EVIDENCE: Final = FrozenOrderedDict.of({
    "construct-item-trait": "trait-bound",
    "trait-declaration": "trait-bound",
    "trait-input": "shared-bound",
    "type-param": "shared-bound",
})
ALL_RULES: Final = FrozenOrderedSet[str]()
PACKAGE: Final = "standards_rust"
SOURCES: Final = "config/resolved"
NIGHTLY: Final = "nightly-2026-11-25"
COMMIT: Final = "739adecd444342128b4ef32cbbd8352856cb1651"


class SiteFields(TypedDict, closed=True):
    path: Path
    line: int
    column: int
    byte_column: int
    end_line: int
    end_column: int
    end_byte_column: int


class SourceProofFields(TypedDict, closed=True):
    source_sha256: str
    identity_sha256: str
    sites: int


class DiagnosticFields(TypedDict, closed=True):
    site: SiteFields
    rule: str
    owner: str
    message: str
    proof: NotRequired[SourceProofFields]
    subjects: NotRequired[FrozenList[str]]


class SearchFields(TypedDict, closed=True):
    definition: str
    selection: Literal["key", "qualified"]
    site: SiteFields
    owner: str
    field: str


class ReportFields(TypedDict, closed=True):
    schema: Literal[2]
    source: Path
    manifest: Path
    package: str
    artifact: Literal["library", "other"]
    profile: Literal["test", "build"]
    target: str
    features: FrozenList[str]
    files: FrozenList[Path]
    findings: FrozenList[DiagnosticFields]
    allowed_macros: FrozenList[SiteFields]
    lookups: NotRequired[FrozenList[SearchFields]]
    ordered_uses: NotRequired[FrozenList[str]]
    positions: NotRequired[FrozenList[str]]


CargoPackageId = NewType("CargoPackageId", str)


class DependencyFields(TypedDict, extra_items=JsonValue):
    path: NotRequired[Path | None]


class PackageFields(TypedDict, extra_items=JsonValue):
    manifest_path: Path
    source: str | None
    dependencies: FrozenList[DependencyFields]
    id: CargoPackageId
    features: FrozenOrderedDict[str, FrozenList[str]]


class WorkspaceFields(TypedDict, extra_items=JsonValue):
    packages: FrozenList[PackageFields]
    workspace_members: FrozenList[CargoPackageId]
    workspace_root: Path


class CargoRecord(TypedDict, extra_items=JsonValue):
    reason: str


class CargoTarget(TypedDict, extra_items=JsonValue):
    src_path: Path


class CargoProfile(TypedDict, extra_items=JsonValue):
    test: bool


class CargoArtifact(TypedDict, extra_items=JsonValue):
    reason: Literal["compiler-artifact"]
    package_id: CargoPackageId
    manifest_path: Path
    target: CargoTarget
    profile: CargoProfile
    fresh: Literal[False]
    features: FrozenList[str]


def failed(message: str, *, fix: str | None = None) -> Verdict:
    return Verdict(status=Failed(reason=Reason(text=message, fix=fix)))


def rustup(*argv: str) -> FrozenList[str]:
    return FrozenList("rustup", "run", NIGHTLY, *argv)


@std.effect.do
def logged(
    context: Context,
    *,
    argv: Iterable[str],
) -> std.effect.Steps[Finished, Never]:
    result = yield from invoked(context, argv=argv)
    yield from kept(log_of(context, name=CHECK), text=result.stderr)
    return result


@std.effect.do
def compile_driver(
    context: Context,
    *,
    binary: Path,
) -> std.effect.Steps[Verdict | None, Never]:
    compiler = yield from logged(context, argv=rustup("rustc", "-vV"))
    if (
        compiler.status
        or f"commit-hash: {COMMIT}" not in compiler.stdout.decode().splitlines()
    ):
        return failed(
            f"Standards resolved analysis needs rustc {NIGHTLY} at {COMMIT}",
            fix=f"rustup toolchain install {NIGHTLY} --component rustc-dev,llvm-tools-preview",
        )
    root = yield from logged(
        context, argv=rustup("rustc", "--print", "sysroot")
    )
    if root.status:
        return failed(
            "resolved analysis could not find the pinned compiler sysroot"
        )
    library = Path(root.stdout.decode().strip()) / "lib"
    with as_file(files(PACKAGE) / SOURCES) as sources:
        built = yield from build_driver(
            context, source=sources / "main.rs", binary=binary, library=library
        )
    if built.status:
        return failed(
            "resolved analysis could not link the pinned compiler driver",
            fix=f"rustup component add --toolchain {NIGHTLY} rustc-dev llvm-tools-preview",
        )
    return None


def build_driver(
    context: Context,
    *,
    source: Path,
    binary: Path,
    library: Path,
) -> Effect[Finished]:
    command = rustup(
        "rustc",
        "--edition=2024",
        source.as_posix(),
        "-L",
        library.as_posix(),
        "-C",
        f"link-arg=-Wl,-rpath,{library.as_posix()}",
        "-o",
        binary.as_posix(),
    )
    return logged(context, argv=command)


@std.effect.effect
async def optional_file(path: Path) -> Result[bool, OSError]:
    match found := await (path >> file_kind):
        case Err(FileNotFoundError()):
            return Ok(False)
        case Err(error):
            return Err(error)
        case Ok(FileKind.REGULAR):
            return Ok(True)
        case Ok():
            error = OSError(str(path))
            return Err(error)
        case _:
            assert_never(found)


@std.effect.do
def cargo_command(
    context: Context,
) -> std.effect.Steps[FrozenList[str], OSError]:
    for name in ("rust-toolchain.toml", "rust-toolchain"):
        if (yield from optional_file(context.project / name)):
            return FrozenList("cargo")
    return rustup("cargo")


def metadata_command(
    cargo: OrderedSequence[str],
    *,
    options: Iterable[str],
) -> FrozenList[str]:
    return FrozenList(*cargo, "metadata", "--format-version=1", *options)


def invalid_utf8(error: UnicodeDecodeError) -> Malformed:
    return Malformed(message=f"Cargo did not return UTF-8 ({error})")


@do
def cargo_metadata(result: Finished) -> Steps[WorkspaceFields, Malformed]:
    if result.status:
        yield from Err(
            Malformed(
                message="Cargo could not describe the workspace for resolved analysis"
            )
        )
    text = yield from utf8(result.stdout).failing_as(invalid_utf8)
    workspace = yield from Json(WorkspaceFields).parse(text)
    packages = workspace.get("packages")
    members = workspace.get("workspace_members")
    if (
        not members
        or not workspace.get("workspace_root").is_absolute()
        or FrozenOrderedSet.of(members)
        - FrozenOrderedSet.of(package.get("id") for package in packages)
        or any(
            not entry.get("manifest_path").is_absolute() for entry in packages
        )
    ):
        yield from Err(
            Malformed(message="Cargo returned incomplete workspace metadata")
        )
    return workspace


@std.effect.do
def cargo_lock(
    workspace: WorkspaceFields,
    *,
    scratch: Path,
) -> std.effect.Steps[Path, OSError]:
    lock = workspace.get("workspace_root") / "Cargo.lock"
    return lock if (yield from optional_file(lock)) else scratch / "Cargo.lock"


def lock_options(lock: Path, *, scratch: Path) -> FrozenList[str]:
    if lock != scratch / "Cargo.lock":
        return FrozenList("--locked")
    return FrozenList("--config", f"resolver.lockfile-path='{lock.as_posix()}'")


@std.effect.do
def check_compiler(
    context: Context,
    *,
    cargo: OrderedSequence[str],
) -> std.effect.Steps[Verdict | None, Never]:
    if cargo == rustup("cargo"):
        return None
    compiler = yield from logged(context, argv=("rustc", "-vV"))
    if (
        compiler.status
        or f"commit-hash: {COMMIT}" not in compiler.stdout.decode().splitlines()
    ):
        return failed(
            f"the Cargo workspace must use {NIGHTLY} for resolved analysis"
        )
    return None


class AnalysisMode(Enum):
    CHECK = "check"
    INVENTORY = "inventory"


def cargo_env(
    binary: Path,
    *,
    evidence: Path,
    target: Path,
    mode: AnalysisMode,
) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "RUSTC_WORKSPACE_WRAPPER": "",
        "RUSTC_WRAPPER": binary.as_posix(),
        "STANDARDS_RUST_REPORT": evidence.as_posix(),
        "STANDARDS_RUST_INVENTORY": "1"
        if mode is AnalysisMode.INVENTORY
        else "0",
        "CARGO_BUILD_BUILD_DIR": (target / "build").as_posix(),
        "CARGO_INCREMENTAL": "0",
    })


def configured_features(
    workspace: WorkspaceFields,
) -> Iterator[FrozenList[str]]:
    yield FrozenList()
    if any(package.get("features") for package in workspace.get("packages")):
        yield FrozenList("--all-features")


@final
@stateful
class Inspection:
    mode: AnalysisMode
    selected: FrozenOrderedSet[str]
    tracer: TracerPort | None

    def measured[T, E](self, work: Effect[T, E], *, phase: str) -> Effect[T, E]:
        if self.tracer is None:
            return work
        return Tracer.provides(self.tracer).provide(work.traced(phase))


@final
@stateful
class Build:
    binary: Path
    cargo: FrozenList[str]
    lock_options: FrozenList[str]
    inspection: Inspection


def create_directory(directory: Path) -> Effect[None, OSError]:
    return directory >> std.files.ensured_directory


@std.effect.do
def cargo_check(
    context: Context,
    *,
    build: Build,
    directory: Path,
    features: OrderedSequence[str],
) -> std.effect.Steps[Finished, Never]:
    evidence = directory / "evidence"
    target = directory / "target"
    result = yield from invoked(
        context,
        argv=(
            *build.cargo,
            "check",
            "--workspace",
            "--all-targets",
            "--keep-going",
            "--message-format=json",
            "--jobs",
            str(context.jobs),
            "--target-dir",
            target.as_posix(),
            *build.lock_options,
            *features,
        ),
        env=cargo_env(
            build.binary,
            evidence=evidence,
            target=target,
            mode=build.inspection.mode,
        ),
    )
    yield from kept(log_of(context, name=CHECK), text=result.stderr)
    yield from kept(
        context.logs / f"{CHECK}-{directory.name}.jsonl",
        text=result.stdout,
        mode="truncate",
    )
    return result


def filesystem_error(error: OSError) -> Malformed:
    return Malformed(message=str(error))


def canonical(path: Path) -> Effect[Path, OSError]:
    return path >> std.files.resolved_path


@std.effect.do
def absolute(
    path: Path,
    *,
    project: Path,
) -> std.effect.Steps[PurePosixPath, Malformed]:
    resolved = yield from canonical(project / path).failing_as(filesystem_error)
    return PurePosixPath(resolved.as_posix())


@std.effect.do
def site(
    fields: SiteFields,
    *,
    project: Path,
) -> std.effect.Steps[Site, Malformed]:
    path = yield from absolute(fields.get("path"), project=project)
    return Site(
        path=path,
        line=fields.get("line"),
        column=fields.get("column"),
        byte_column=fields.get("byte_column"),
        end_line=fields.get("end_line"),
        end_column=fields.get("end_column"),
        end_byte_column=fields.get("end_byte_column"),
    )


@std.effect.do
def diagnostic(
    fields: DiagnosticFields,
    *,
    project: Path,
) -> std.effect.Steps[Diagnostic, Malformed]:
    location = yield from site(fields.get("site"), project=project)
    proof = fields.get("proof")
    return Diagnostic(
        site=location,
        rule=fields.get("rule"),
        owner=fields.get("owner"),
        message=fields.get("message"),
        proof=SourceProof(
            source_sha256=proof.get("source_sha256"),
            identity_sha256=proof.get("identity_sha256"),
            sites=proof.get("sites"),
        )
        if proof is not None
        else None,
    )


@std.effect.do
def confirmed_sources(
    project: Path,
    *,
    reports: OrderedSequence[Report],
    texts: OrderedMapping[PurePosixPath, str],
) -> std.effect.Steps[OrderedMapping[PurePosixPath, str], Never]:
    paths = FrozenOrderedSet.of(
        row.site.path
        for report in reports
        for row in report.findings
        if row.proof is not None and row.site.path.is_relative_to(project)
    )

    @std.effect.do
    def confirmed(
        path: PurePosixPath,
    ) -> std.effect.Steps[tuple[PurePosixPath, str] | None, Never]:
        name = path.relative_to(project)
        match texts.get(name):
            case None:
                return None
            case text:
                observed = (project / name) >> std.files.read(bytes)
                match (yield from observed.merged()):
                    case bytes() as content if content == text.encode():
                        return path, sha256(content).hexdigest()
                    case _:
                        return None

    entries = yield from (Ok(paths) >> each(confirmed, at_once=1))
    return FrozenOrderedDict.of_pairs(
        entry for entry in entries if entry is not None
    )


@std.effect.do
def report(
    fields: ReportFields,
    *,
    project: Path,
    selected: OrderedSet[str] = ALL_RULES,
) -> std.effect.Steps[Report, Malformed]:
    source = yield from absolute(fields.get("source"), project=project)
    manifest = yield from absolute(fields.get("manifest"), project=project)
    inputs = FrozenList[Path]() if selected else fields.get("files")
    macros = (
        FrozenList[SiteFields]() if selected else fields.get("allowed_macros")
    )
    matches = FrozenList.of(
        entry
        for entry in fields.get("findings")
        if not selected or entry.get("rule") in selected
    )
    loaded_files = yield from (
        Ok(inputs) >> each(partial(absolute, project=project), at_once=1)
    )
    diagnostics = yield from (
        Ok(matches) >> each(partial(diagnostic, project=project), at_once=1)
    )
    allowed = yield from (
        Ok(macros) >> each(partial(site, project=project), at_once=1)
    )
    features = fields.get("features")
    return Report(
        target=Target(
            source=source,
            manifest=manifest,
            profile=TargetKind(fields.get("profile")),
            features=FrozenList.of(sorted(features)),
        ),
        package=fields.get("package"),
        platform=fields.get("target"),
        files=loaded_files,
        findings=diagnostics,
        allowed_macros=allowed,
    )


@std.effect.do
def evidence_files(
    directory: Path,
    *,
    pattern: str,
) -> std.effect.Steps[OrderedSequence[Path], OSError]:
    matches = partial(glob, pattern, root_dir=directory, include_hidden=True)
    names = yield from blocking.call(std.result.catching(OSError)(matches))
    return FrozenList.of(directory / name for name in sorted(names))


def evidence_text(path: Path) -> Effect[str, Malformed]:
    contents = (path >> std.files.read(bytes)).failing_as(filesystem_error)
    return contents >> partial(decoded_text, path=path)


def definition(search: SearchFields) -> str:
    return search.get("definition")


def disagreeing(searches: OrderedSequence[SearchFields]) -> bool:
    return any(
        first.get("selection") != second.get("selection")
        and first.get("site") != second.get("site")
        for first in searches
        for second in searches
    )


def lookup_review(search: SearchFields) -> DiagnosticFields:
    field = search.get("field")
    return DiagnosticFields(
        site=search.get("site"),
        rule="model-lookup-agreement",
        owner=search.get("owner"),
        message=f"One search of `{field}` takes the first matching key. Another also checks its value. For unique declarations share one checked lookup and test both duplicate orders. Preserve deliberate priority.",
    )


class Implementation(NamedTuple):
    subject: str
    path: Path
    line: int
    column: int


def implementations(rows: OrderedSequence[ReportFields]) -> OrderedSet[str]:
    def locations(report: ReportFields) -> Iterator[Implementation]:
        for row in report.get("findings"):
            if row.get("rule") not in {"impl-trait", "extension-impl"}:
                continue
            site = row.get("site")
            for subject in row.get("subjects", ()):
                yield Implementation(
                    subject,
                    site.get("path"),
                    site.get("line"),
                    site.get("column"),
                )

    sites = FrozenOrderedSet.of(
        site for report in rows for site in locations(report)
    )
    counts = (site.subject for site in sites) ^ tallied()
    aliases = (
        row
        for report in rows
        for row in report.get("findings")
        if row.get("rule") == "blanket-bound"
    )
    blanket = FrozenOrderedSet.of(
        subject for row in aliases for subject in row.get("subjects", ())
    )
    return blanket | FrozenOrderedSet.of(
        name for name, count in counts.items() if count > 1
    )


def workspace_finding(
    row: DiagnosticFields,
    *,
    shared: OrderedSet[str],
    ordered: OrderedSet[str],
) -> DiagnosticFields | None:
    rule = row.get("rule")
    subjects = row.get("subjects")
    if not subjects:
        return row
    if rule == "ordered-key":
        return row if all(name in ordered for name in subjects) else None
    if not all(name in shared for name in subjects):
        return None if rule in {"trait-declaration", "trait-input"} else row
    if rule in {"impl-trait", "construct-item-impl-type"}:
        return None
    match SHARED_EVIDENCE.get(rule):
        case None:
            return row
        case evidence:
            return DiagnosticFields(
                site=row.get("site"),
                rule=evidence,
                owner=row.get("owner"),
                message="Several workspace implementations use this trait",
            )


def reviewed(
    fields: ReportFields,
    *,
    conflicts: OrderedSet[str],
    shared: OrderedSet[str],
    ordered: OrderedSet[str],
) -> ReportFields:
    additional = (
        lookup_review(search)
        for search in fields.get("lookups", ())
        if definition(search) in conflicts
    )
    findings = (
        diagnostic
        for row in fields.get("findings")
        if row.get("rule") not in {"extension-impl", "blanket-bound"}
        and (
            diagnostic := workspace_finding(row, shared=shared, ordered=ordered)
        )
        is not None
    )
    return ReportFields(
        schema=fields.get("schema"),
        source=fields.get("source"),
        manifest=fields.get("manifest"),
        package=fields.get("package"),
        artifact=fields.get("artifact"),
        profile=fields.get("profile"),
        target=fields.get("target"),
        features=fields.get("features"),
        files=fields.get("files"),
        findings=FrozenList(*findings, *additional),
        allowed_macros=fields.get("allowed_macros"),
    )


@std.effect.do
def build_reports(
    directory: Path,
) -> std.effect.Steps[FrozenList[ReportFields], Malformed]:
    rows = yield from (
        evidence_files(directory, pattern="*.json").failing_as(filesystem_error)
        >> each(evidence_text, at_once=1)
        >> sorted
        >> each(Json(ReportFields).parse, at_once=1)
    )
    searches = (search for row in rows for search in row.get("lookups", ()))
    tables = searches ^ grouped(by=definition)
    conflicts = FrozenOrderedSet.of(
        key for key, entries in tables.items() if disagreeing(entries)
    )
    shared = implementations(rows)
    positions = FrozenOrderedSet.of(
        name for row in rows for name in row.get("positions", ())
    )
    ordered = FrozenOrderedSet.of(
        name
        for row in rows
        for name in row.get("ordered_uses", ())
        if name not in positions
    )
    return FrozenList.of(
        reviewed(row, conflicts=conflicts, shared=shared, ordered=ordered)
        for row in rows
    )


@std.effect.do
def decoded_reports(
    directory: Path,
    *,
    project: Path,
    selected: OrderedSet[str],
) -> std.effect.Steps[FrozenList[Report], Malformed]:
    reports = yield from (
        build_reports(directory / "evidence")
        >> each(partial(report, project=project, selected=selected), at_once=1)
    )
    return reports


@do
def artifact(line: str) -> Steps[CargoArtifact | None, Malformed]:
    record = yield from Json(CargoRecord).parse(line)
    if record.get("reason") == "compiler-artifact":
        found = yield from Json(CargoArtifact).parse(line)
        return found
    return None


@std.effect.do
def target_of(
    artifact: CargoArtifact,
    *,
    project: Path,
) -> std.effect.Steps[Target, Malformed]:
    target = artifact.get("target")
    profile = artifact.get("profile")
    source = yield from absolute(target.get("src_path"), project=project)
    manifest = yield from absolute(
        artifact.get("manifest_path"), project=project
    )
    features = artifact.get("features")
    return Target(
        source=source,
        manifest=manifest,
        profile=TargetKind.TEST if profile.get("test") else TargetKind.BUILD,
        features=FrozenList.of(sorted(features)),
    )


@std.effect.do
def expected_targets(
    text: str,
    *,
    workspace: WorkspaceFields,
    project: Path,
) -> std.effect.Steps[FrozenList[Target], Malformed]:
    lines = text.splitlines()
    artifacts = yield from collected(map(artifact, lines))
    targets = yield from std.effect.collected(
        (
            target_of(entry, project=project)
            for entry in artifacts
            if entry is not None
            if entry.get("package_id") in workspace.get("workspace_members")
        ),
        at_once=1,
    )
    return targets


@std.effect.do
def verified(
    context: Context,
    *,
    build: Build,
    features: OrderedSequence[str],
    directory: Path,
    workspace: WorkspaceFields,
) -> std.effect.Steps[FrozenList[Report] | Verdict, Malformed]:
    yield from create_directory(directory / "evidence").failing_as(
        filesystem_error
    )
    inspection = build.inspection
    cargo = cargo_check(
        context, build=build, directory=directory, features=features
    )
    finished = yield from inspection.measured(cargo, phase="resolved.build")
    evidence = checked_reports(
        context,
        directory=directory,
        finished=finished,
        workspace=workspace,
        selected=inspection.selected,
    )
    reports = yield from inspection.measured(
        evidence, phase="resolved.evidence"
    )
    return reports


@std.effect.do
def checked_reports(
    context: Context,
    *,
    directory: Path,
    finished: Finished,
    workspace: WorkspaceFields,
    selected: OrderedSet[str],
) -> std.effect.Steps[FrozenList[Report] | Verdict, Malformed]:
    if finished.status:
        return failed(
            "Cargo could not complete resolved analysis; see resolved.log"
        )
    emitted = yield from decoded_reports(
        directory, project=context.project, selected=selected
    )
    text = yield from utf8(finished.stdout).failing_as(invalid_utf8)
    expected = yield from expected_targets(
        text, workspace=workspace, project=context.project
    )
    if not expected or uncovered(
        expected, observed=(row.target for row in emitted)
    ):
        return failed(
            "Cargo target coverage differs from the compiler analysis; see resolved.log"
        )
    return emitted


@std.effect.do
def workspace_reports(
    context: Context,
    *,
    binary: Path,
    cargo: OrderedSequence[str],
    scratch: Path,
    inspection: Inspection,
) -> std.effect.Steps[FrozenList[Report] | Verdict, Malformed]:
    command = metadata_command(cargo, options=("--no-deps",))
    viewed = yield from logged(context, argv=command)
    workspace = yield from cargo_metadata(viewed)
    lock = yield from cargo_lock(workspace, scratch=scratch).failing_as(
        filesystem_error
    )
    build = Build(
        binary=binary,
        cargo=FrozenList.of(cargo),
        lock_options=lock_options(lock, scratch=scratch),
        inspection=inspection,
    )
    reports = yield from std.effect.collected(
        (
            verified(
                context,
                build=build,
                features=features,
                directory=scratch / str(index),
                workspace=workspace,
            )
            for index, features in enumerate(configured_features(workspace))
        ),
        at_once=1,
    )
    if (
        failure := next(
            (result for result in reports if isinstance(result, Verdict)), None
        )
    ) is not None:
        return failure
    return FrozenList.of(
        row
        for result in reports
        if not isinstance(result, Verdict)
        for row in result
    )


@std.effect.do
def inventory_written(
    context: Context,
    *,
    scratch: Path,
) -> std.effect.Steps[None, Malformed]:
    builds = yield from (
        evidence_files(scratch, pattern="*/evidence").failing_as(
            filesystem_error
        )
        >> each(build_reports, at_once=1)
    )
    rows = FrozenList.of(row for build in builds for row in build)
    encoded = yield from Json(
        FrozenList[ReportFields], tags=Tags.OMITTED
    ).render(rows)
    _ = yield from (
        encoded.encode()
        >> std.files.write(bytes, mode="replace")
        >> context.logs / "inventory.json"
    ).failing_as(filesystem_error)
    return None


@std.effect.do
def analysed(
    context: Context,
    *,
    mode: AnalysisMode = AnalysisMode.CHECK,
    prebuilt: Path | None = None,
    selected: OrderedSet[str] = ALL_RULES,
    tracer: TracerPort | None = None,
) -> std.effect.Steps[FrozenList[Report] | Verdict, Malformed, Scope]:
    scratch = yield from scratch_directory(
        context.environment, prefix="standards-rust-resolved-"
    ).failing_as(filesystem_error)
    cargo = yield from cargo_command(context).failing_as(filesystem_error)
    if failure := (yield from check_compiler(context, cargo=cargo)):
        return failure
    inspection = Inspection(
        mode=mode, selected=FrozenOrderedSet.of(selected), tracer=tracer
    )
    binary = (
        prebuilt if prebuilt is not None else scratch / "standards-rust-driver"
    )
    if prebuilt is None:
        driver = compile_driver(context, binary=binary)
        if unavailable := (
            yield from inspection.measured(driver, phase="resolved.driver")
        ):
            return unavailable
    result = yield from workspace_reports(
        context,
        binary=binary,
        cargo=cargo,
        scratch=scratch,
        inspection=inspection,
    )
    match result:
        case FrozenList() if mode is AnalysisMode.INVENTORY:
            write = inventory_written(context, scratch=scratch)
            _ = yield from inspection.measured(write, phase="resolved.write")
        case _:
            pass
    return result


@std.effect.do
def report_outcome(
    context: Context,
    *,
    reports: Iterable[Report],
    rules: Iterable[str],
) -> std.effect.Steps[Outcome, Malformed]:
    project = yield from absolute(Path(), project=context.project)
    active = FrozenOrderedSet.of(rules)
    rows = FrozenList.of(
        row for row in findings(reports, project=project) if row.rule in active
    )
    exceptions = yield from blocking.call(
        partial(exceptions_at, context.project)
    )
    return outcome(exceptions, diagnostics=rows, project=project, rules=active)


@std.effect.effect
async def reported(
    context: Context,
    *,
    reports: Iterable[Report],
    rules: Iterable[str],
) -> Result[Verdict, Never]:
    result = await report_outcome(context, reports=reports, rules=rules)
    return await (context >> verdict_logged(check=CHECK, result=result))


def unreadable(error: Malformed, *, context: Context) -> Effect[Verdict]:
    return blocking.call(partial(undecoded, context, check=CHECK, error=error))


@std.effect.do
def checked(
    context: Context,
    *,
    prebuilt: Path | None = None,
) -> std.effect.Steps[Verdict, Never, Scope]:
    match (yield from analysed(context, prebuilt=prebuilt).merged()):
        case Malformed() as error:
            failure = yield from unreadable(error, context=context)
            return failure
        case Verdict() as verdict:
            return verdict
        case reports:
            result = yield from reported(context, reports=reports, rules=RULES)
            return result


def source_paths() -> FrozenList[str]:
    source = Path(__file__).absolute()
    package = source.parent.parent
    return FrozenList(
        (package / SOURCES).as_posix(),
        source.as_posix(),
        (package / "rules" / "resolved.py").as_posix(),
    )
