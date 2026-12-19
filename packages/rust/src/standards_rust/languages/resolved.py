import os
import sys
from asyncio import to_thread
from enum import Enum
from functools import partial
from glob import glob
from importlib.resources import as_file, files
from pathlib import Path, PurePosixPath
from typing import (
    Final,
    Literal,
    NewType,
    NotRequired,
    TypedDict,
    assert_never,
    final,
)
lazy from collections.abc import Iterable, Iterator

from checks.base.pins import Pins
from checks.base.values import Failed, Outcome, Reason, Verdict
from checks.languages.judging import (
    decoded_text,
    exceptions_at,
    ruled,
    undecoded,
    utf8,
)
from checks.plan.declaration import Context, Finished
from checks.runtime.git import worktree
from checks.runtime.installed_tools import read_pins, standards
from checks.runtime.process import SUBPROCESSES, invoked, kept
from checks.runtime.runner import log_of
from std import effect
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.effect import Effect, Scope, threaded
from std.files import (
    FileKind,
    file_kind,
    read_bytes,
    temp_directory,
    write_bytes,
)
from std.record import record
from std.result import Err, Ok, Result, Steps, collected, do
from std.runtime import run
from std.schema import Malformed

from standards_rust.rules.resolved import (
    CHECK,
    RULES,
    Diagnostic,
    Report,
    Site,
    Target,
    TargetKind,
    findings,
    outcome,
    uncovered,
)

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


class DiagnosticFields(TypedDict, closed=True):
    site: SiteFields
    rule: str
    owner: str
    message: str


class ReportFields(TypedDict, closed=True):
    schema: Literal[1]
    source: Path
    manifest: Path
    package: str
    library: bool
    test: bool
    target: str
    features: FrozenList[str]
    files: FrozenList[Path]
    findings: FrozenList[DiagnosticFields]
    allowed_macros: FrozenList[SiteFields]


CargoPackageId = NewType("CargoPackageId", str)


class DependencyFields(TypedDict, extra_items=json.Value):
    path: NotRequired[Path | None]


class PackageFields(TypedDict, extra_items=json.Value):
    manifest_path: Path
    source: str | None
    dependencies: FrozenList[DependencyFields]
    id: CargoPackageId
    features: FrozenOrderedDict[str, FrozenList[str]]


class WorkspaceFields(TypedDict, extra_items=json.Value):
    packages: FrozenList[PackageFields]
    workspace_members: FrozenList[CargoPackageId]
    workspace_root: Path


class CargoRecord(TypedDict, extra_items=json.Value):
    reason: str


class CargoTarget(TypedDict, extra_items=json.Value):
    src_path: Path


class CargoProfile(TypedDict, extra_items=json.Value):
    test: bool


class CargoArtifact(TypedDict, extra_items=json.Value):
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
    return FrozenList(("rustup", "run", NIGHTLY, *argv))


def logged(context: Context, *, argv: Iterable[str]) -> Finished:
    result = invoked(context, argv=argv)
    kept(log_of(context, name=CHECK), text=result.stderr)
    return result


def compile_driver(context: Context, *, binary: Path) -> Verdict | None:
    compiler = logged(context, argv=rustup("rustc", "-vV"))
    if (
        compiler.status
        or f"commit-hash: {COMMIT}" not in compiler.stdout.decode().splitlines()
    ):
        return failed(
            f"Standards resolved analysis needs rustc {NIGHTLY} at {COMMIT}",
            fix=f"rustup toolchain install {NIGHTLY} --component rustc-dev,llvm-tools-preview",
        )
    root = logged(context, argv=rustup("rustc", "--print", "sysroot"))
    if root.status:
        return failed(
            "resolved analysis could not find the pinned compiler sysroot"
        )
    library = Path(root.stdout.decode().strip()) / "lib"
    with as_file(files(PACKAGE) / SOURCES) as sources:
        built = build_driver(
            context, source=sources / "main.rs", binary=binary, library=library
        )
    if built.status:
        return failed(
            "resolved analysis could not link the pinned compiler driver",
            fix=f"rustup component add --toolchain {NIGHTLY} rustc-dev llvm-tools-preview",
        )
    return None


def build_driver(
    context: Context, *, source: Path, binary: Path, library: Path
) -> Finished:
    return logged(
        context,
        argv=rustup(
            "rustc",
            "--edition=2024",
            source.as_posix(),
            "-L",
            library.as_posix(),
            "-C",
            f"link-arg=-Wl,-rpath,{library.as_posix()}",
            "-o",
            binary.as_posix(),
        ),
    )


def cargo_command(context: Context) -> FrozenList[str]:
    if any(
        is_file(context.project / name)
        for name in ("rust-toolchain.toml", "rust-toolchain")
    ):
        return FrozenList(("cargo",))
    return rustup("cargo")


def metadata_command(
    context: Context, *, options: Iterable[str]
) -> FrozenList[str]:
    return FrozenList((
        *cargo_command(context),
        "metadata",
        "--format-version=1",
        *options,
    ))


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
    raw = yield from json.decode(text)
    workspace = yield from as_type[WorkspaceFields](raw)
    packages = workspace.get("packages")
    members = workspace.get("workspace_members")
    if (
        not members
        or not workspace.get("workspace_root").is_absolute()
        or FrozenOrderedSet(members)
        - FrozenOrderedSet(package.get("id") for package in packages)
        or any(
            not entry.get("manifest_path").is_absolute() for entry in packages
        )
    ):
        yield from Err(
            Malformed(message="Cargo returned incomplete workspace metadata")
        )
    return workspace


def lock_options(lock: Path, *, scratch: Path) -> FrozenList[str]:
    if is_file(lock):
        return FrozenList(("--locked",))
    return FrozenList((
        "--config",
        f"resolver.lockfile-path='{(scratch / 'Cargo.lock').as_posix()}'",
    ))


def check_compiler(context: Context) -> Verdict | None:
    if cargo_command(context) == rustup("cargo"):
        return None
    compiler = logged(context, argv=("rustc", "-vV"))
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
        yield FrozenList(("--all-features",))


@final
@record
class Build:
    binary: Path
    lock_options: FrozenList[str]
    mode: AnalysisMode


@effect.catching(OSError)
async def create_directory(directory: Path) -> None:
    await to_thread(directory.mkdir, parents=True, exist_ok=True)


@do
def cargo_check(
    context: Context,
    *,
    build: Build,
    directory: Path,
    features: OrderedSequence[str],
) -> Steps[Finished, Malformed]:
    evidence = directory / "evidence"
    _ = yield from run(create_directory(evidence), core_limit=1).failing_as(
        filesystem_error
    )
    target = directory / "target"
    result = invoked(
        context,
        argv=(
            *cargo_command(context),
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
            mode=build.mode,
        ),
    )
    kept(log_of(context, name=CHECK), text=result.stderr)
    kept(
        context.logs / f"{CHECK}-{directory.name}.jsonl",
        text=result.stdout,
        mode="wb",
    )
    return result


def filesystem_error(error: OSError) -> Malformed:
    return Malformed(message=str(error))


def is_file(path: Path) -> bool:
    return run(file_kind(path), core_limit=1) == Ok(FileKind.REGULAR)


@effect.catching(OSError)
async def canonical(path: Path) -> Path:
    return await to_thread(path.resolve)


def absolute(path: Path, *, project: Path) -> PurePosixPath:
    match found := run(canonical(project / path), core_limit=1):
        case Ok(resolved):
            return PurePosixPath(resolved.as_posix())
        case Err(error):
            raise error
        case _:
            assert_never(found)


def site(fields: SiteFields, *, project: Path) -> Site:
    return Site(
        path=absolute(fields.get("path"), project=project),
        line=fields.get("line"),
        column=fields.get("column"),
        byte_column=fields.get("byte_column"),
        end_line=fields.get("end_line"),
        end_column=fields.get("end_column"),
        end_byte_column=fields.get("end_byte_column"),
    )


def diagnostic(fields: DiagnosticFields, *, project: Path) -> Diagnostic:
    return Diagnostic(
        site=site(fields.get("site"), project=project),
        rule=fields.get("rule"),
        owner=fields.get("owner"),
        message=fields.get("message"),
    )


def report(fields: ReportFields, *, project: Path) -> Report:
    return Report(
        target=Target(
            source=absolute(fields.get("source"), project=project),
            manifest=absolute(fields.get("manifest"), project=project),
            profile=TargetKind.TEST if fields.get("test") else TargetKind.BUILD,
            features=FrozenList(
                sorted(fields.get("features")),
            ),
        ),
        package=fields.get("package"),
        platform=fields.get("target"),
        files=FrozenList(
            map(partial(absolute, project=project), fields.get("files"))
        ),
        findings=FrozenList(
            map(partial(diagnostic, project=project), fields.get("findings"))
        ),
        allowed_macros=FrozenList(
            map(partial(site, project=project), fields.get("allowed_macros"))
        ),
    )


@effect.catching(OSError)
async def evidence_files(
    directory: Path, *, pattern: str
) -> OrderedSequence[Path]:
    names = await to_thread(
        glob, pattern, root_dir=directory, include_hidden=True
    )
    return FrozenList(directory / name for name in sorted(names))


def evidence_text(path: Path) -> Result[str, Malformed]:
    contents = run(read_bytes(path), core_limit=1).failing_as(filesystem_error)
    return contents >> partial(decoded_text, path=path)


@do
def decoded_reports(
    directory: Path, *, project: Path
) -> Steps[FrozenList[Report], Malformed]:
    paths = yield from run(
        evidence_files(directory / "evidence", pattern="*.json"), core_limit=1
    ).failing_as(filesystem_error)
    reports = yield from collected(
        evidence_text(path)
        >> json.decode
        >> as_type[ReportFields]
        >> partial(report, project=project)
        for path in paths
    )
    return reports


@do
def artifact(line: str) -> Steps[CargoArtifact | None, Malformed]:
    raw = yield from json.decode(line)
    record = yield from as_type[CargoRecord](raw)
    if record.get("reason") == "compiler-artifact":
        found = yield from as_type[CargoArtifact](raw)
        return found
    return None


def target_of(artifact: CargoArtifact, *, project: Path) -> Target:
    target = artifact.get("target")
    profile = artifact.get("profile")
    return Target(
        source=absolute(target.get("src_path"), project=project),
        manifest=absolute(artifact.get("manifest_path"), project=project),
        profile=TargetKind.TEST if profile.get("test") else TargetKind.BUILD,
        features=FrozenList(sorted(artifact.get("features"))),
    )


@do
def expected_targets(
    text: str, *, workspace: WorkspaceFields, project: Path
) -> Steps[FrozenList[Target], Malformed]:
    artifacts = yield from collected(map(artifact, text.splitlines()))
    return FrozenList(
        target_of(entry, project=project)
        for entry in artifacts
        if entry is not None
        if entry.get("package_id") in workspace.get("workspace_members")
    )


@do
def verified(
    context: Context,
    *,
    result: Result[Finished, Malformed],
    directory: Path,
    workspace: WorkspaceFields,
) -> Steps[FrozenList[Report] | Verdict, Malformed]:
    finished = yield from result
    emitted = yield from decoded_reports(directory, project=context.project)
    if finished.status:
        return failed(
            "Cargo could not complete resolved analysis; see resolved.log"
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


@do
def workspace_reports(
    context: Context,
    *,
    binary: Path,
    scratch: Path,
    mode: AnalysisMode,
) -> Steps[FrozenList[Report] | Verdict, Malformed]:
    viewed = logged(
        context, argv=metadata_command(context, options=("--no-deps",))
    )
    workspace = yield from cargo_metadata(viewed)
    build = Build(
        binary=binary,
        lock_options=lock_options(
            workspace.get("workspace_root") / "Cargo.lock", scratch=scratch
        ),
        mode=mode,
    )
    reports = yield from collected(
        verified(
            context,
            result=cargo_check(
                context,
                build=build,
                directory=directory,
                features=features,
            ),
            directory=directory,
            workspace=workspace,
        )
        for index, features in enumerate(configured_features(workspace))
        if (directory := scratch / str(index))
    )
    return next(
        (result for result in reports if isinstance(result, Verdict)),
        FrozenList(
            row
            for result in reports
            if not isinstance(result, Verdict)
            for row in result
        ),
    )


@do
def inventory_written(
    context: Context, *, scratch: Path
) -> Steps[None, Malformed]:
    paths = yield from run(
        evidence_files(scratch, pattern="*/evidence/*.json"), core_limit=1
    ).failing_as(filesystem_error)
    payloads = yield from collected(map(evidence_text, paths))
    raw = yield from collected(map(json.decode, sorted(payloads)))
    encoded = yield from json.encode(raw)
    _ = yield from run(
        write_bytes(
            context.logs / "inventory.json", encoded.encode(), mode="replace"
        ),
        core_limit=1,
    ).failing_as(filesystem_error)
    return None


def analyse_in(
    scratch: Path, *, context: Context, mode: AnalysisMode
) -> Result[FrozenList[Report] | Verdict, Malformed]:
    binary = scratch / "standards-rust-driver"
    if failure := check_compiler(context) or compile_driver(
        context, binary=binary
    ):
        return Ok(failure)
    match result := workspace_reports(
        context, binary=binary, scratch=scratch, mode=mode
    ):
        case Ok(FrozenList()) if mode is AnalysisMode.INVENTORY:
            return inventory_written(context, scratch=scratch) >> result
        case _:
            return result


def analysis_directory() -> Effect[Path, Malformed, Scope]:
    return temp_directory(prefix="standards-rust-resolved-").failing_as(
        filesystem_error
    )


def analysed(
    context: Context, *, mode: AnalysisMode = AnalysisMode.CHECK
) -> Result[FrozenList[Report] | Verdict, Malformed]:
    return run(
        analysis_directory()
        >> partial(threaded_analysis, context=context, mode=mode),
        core_limit=1,
    )


def threaded_analysis(
    scratch: Path, *, context: Context, mode: AnalysisMode
) -> Effect[FrozenList[Report] | Verdict, Malformed]:
    return threaded(partial(analyse_in, scratch, context=context, mode=mode))


@do
def report_outcome(
    context: Context, *, reports: Iterable[Report], rules: Iterable[str]
) -> Steps[Outcome, Malformed]:
    project = absolute(Path(), project=context.project)
    active = FrozenOrderedSet(rules)
    rows = FrozenList(
        row for row in findings(reports, project=project) if row.rule in active
    )
    exceptions = yield from exceptions_at(context.project)
    return outcome(exceptions, diagnostics=rows, project=project, rules=active)


def reported(
    context: Context, *, reports: Iterable[Report], rules: Iterable[str]
) -> Verdict:
    return ruled(
        context,
        check=CHECK,
        judge=partial(report_outcome, context, reports=reports, rules=rules),
    )


def checked(context: Context) -> Verdict:
    match analysed(context):
        case Err(error):
            return undecoded(context, check=CHECK, error=error)
        case Ok(Verdict() as verdict):
            return verdict
        case Ok(FrozenList() as reports):
            return reported(context, reports=reports, rules=RULES)
        case _:
            return failed("resolved analysis returned an invalid report")


def source_paths() -> FrozenList[str]:
    source = Path(__file__).absolute()
    package = source.parent.parent
    return FrozenList((
        (package / SOURCES).as_posix(),
        source.as_posix(),
        (package / "rules" / "resolved.py").as_posix(),
    ))


INVENTORY_USAGE: Final = "python -m standards_rust inventory PROJECT OUTPUT\n"


def main() -> int:
    match sys.argv:
        case [_, "inventory", project, output]:
            return configured_inventory(
                project=Path(project), output=Path(output)
            )
        case [_, "--help"]:
            _ = sys.stdout.write(INVENTORY_USAGE)
            return 0
        case _:
            _ = sys.stderr.write(INVENTORY_USAGE)
            return 2


def configured_inventory(*, project: Path, output: Path) -> int:
    home = standards()
    match read_pins(home):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case pinned:
            return run_inventory(
                project=project, output=output, home=home, pins=pinned.value
            )


@effect.catching(OSError)
async def inventory_paths(
    project: Path, *, output: Path
) -> Result[tuple[Path, Path], OSError]:
    root = await to_thread(project.resolve)
    logs = await to_thread(output.resolve)
    match created := await create_directory(logs):
        case Err(error):
            return Err(error)
        case Ok():
            return Ok((root, logs))
        case _:
            assert_never(created)


def run_inventory(
    *, project: Path, output: Path, home: Path, pins: Pins
) -> int:
    match paths := run(inventory_paths(project, output=output), core_limit=1):
        case Err(error):
            _ = sys.stderr.write(f"{error}\n")
            return 2
        case Ok((root, logs)):
            pass
        case _:
            assert_never(paths)
    context = Context(
        project=root,
        standards=home,
        pins=pins,
        snapshot=worktree(root),
        logs=logs,
        tools=SUBPROCESSES,
        environment=FrozenOrderedDict.of(os.environ),
    )
    match analysed(context, mode=AnalysisMode.INVENTORY):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case Ok(Verdict(status=Failed(reason=Reason(text=reason)))):
            _ = sys.stderr.write(f"{reason}\n")
            return 1
        case Ok(Verdict()):
            return 1
        case _:
            return 0
