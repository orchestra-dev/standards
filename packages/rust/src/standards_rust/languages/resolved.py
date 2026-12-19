import os
import sys
from functools import partial
from importlib.resources import as_file, files
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Final, Literal, NewType, TypedDict, final
lazy from collections.abc import Iterable, Iterator

from checks.base.pins import Pins
from checks.base.values import Failed, Outcome, Reason, Verdict
from checks.languages.judging import exceptions_at, ruled, undecoded
from checks.plan.declaration import Context, Finished
from checks.runtime.git import worktree
from checks.runtime.installed_tools import read_pins, standards
from checks.runtime.process import SUBPROCESSES, invoked, kept
from checks.runtime.runner import log_of
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed

from standards_rust.rules.resolved import (
    CHECK,
    HOST,
    RULES,
    Diagnostic,
    Report,
    Site,
    Target,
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


class PackageFields(TypedDict, extra_items=json.Value):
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
        (context.project / name).is_file()
        for name in ("rust-toolchain.toml", "rust-toolchain")
    ):
        return FrozenList(("cargo",))
    return rustup("cargo")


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


def cargo_env(
    binary: Path,
    *,
    evidence: Path,
    target: Path,
    inventory: bool,
) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "RUSTC_WORKSPACE_WRAPPER": binary.as_posix(),
        "RUSTC_WRAPPER": "",
        "STANDARDS_RUST_REPORT": evidence.as_posix(),
        "STANDARDS_RUST_INVENTORY": "1" if inventory else "0",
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
    locked: bool
    inventory: bool


def cargo_check(
    context: Context,
    *,
    build: Build,
    directory: Path,
    features: OrderedSequence[str],
) -> Finished:
    evidence = directory / "evidence"
    target = directory / "target"
    evidence.mkdir(parents=True)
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
            *(("--locked",) if build.locked else ()),
            *features,
        ),
        env=cargo_env(
            build.binary,
            evidence=evidence,
            target=target,
            inventory=build.inventory,
        ),
    )
    kept(log_of(context, name=CHECK), text=result.stderr)
    kept(
        context.logs / f"{CHECK}-{directory.name}.jsonl",
        text=result.stdout,
        mode="wb",
    )
    return result


def absolute(path: Path, *, project: Path) -> PurePosixPath:
    return PurePosixPath((project / path).resolve().as_posix())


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
            test=fields.get("test"),
            features=FrozenList(
                sorted(fields.get("features")),
            ),
        ),
        package=fields.get("package"),
        library=fields.get("library"),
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


def decoded_reports(
    directory: Path, *, project: Path
) -> Result[FrozenList[Report], Malformed]:
    return collected(
        json.decode(path.read_text(encoding="utf-8"))
        >> as_type[ReportFields]
        >> partial(report, project=project)
        for path in sorted((directory / "evidence").glob("*.json"))
    )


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
        test=profile.get("test"),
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
    result: Finished,
    directory: Path,
    workspace: WorkspaceFields,
) -> Steps[FrozenList[Report] | Verdict, Malformed]:
    emitted = yield from decoded_reports(directory, project=context.project)
    if result.status:
        return failed(
            "Cargo could not complete resolved analysis; see resolved.log"
        )
    expected = yield from expected_targets(
        result.stdout.decode(), workspace=workspace, project=context.project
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
    inventory: bool,
) -> Steps[FrozenList[Report] | Verdict, Malformed]:
    viewed = logged(
        context,
        argv=(
            *cargo_command(context),
            "metadata",
            "--format-version=1",
            "--no-deps",
        ),
    )
    if viewed.status:
        return failed(
            "Cargo could not describe the workspace for resolved analysis"
        )
    raw = yield from json.decode(viewed.stdout.decode())
    workspace = yield from as_type[WorkspaceFields](raw)
    build = Build(
        binary=binary,
        locked=(workspace.get("workspace_root") / "Cargo.lock").is_file(),
        inventory=inventory,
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
    raw = yield from collected(
        json.decode(payload)
        for payload in sorted(
            path.read_text(encoding="utf-8")
            for path in scratch.glob("*/evidence/*.json")
        )
    )
    encoded = yield from json.encode(raw)
    kept(context.logs / "inventory.json", text=encoded.encode(), mode="wb")
    return None


def analysed(
    context: Context, *, inventory: bool = False
) -> Result[FrozenList[Report] | Verdict, Malformed]:
    with TemporaryDirectory(prefix="standards-rust-resolved-") as directory:
        scratch = Path(directory)
        binary = scratch / "standards-rust-driver"
        if failure := check_compiler(context) or compile_driver(
            context, binary=binary
        ):
            return Ok(failure)
        result = workspace_reports(
            context, binary=binary, scratch=scratch, inventory=inventory
        )
        match result:
            case Ok(FrozenList()) if inventory:
                return inventory_written(context, scratch=scratch) >> result
            case _:
                return result


@do
def report_outcome(
    context: Context, *, reports: Iterable[Report], rules: Iterable[str]
) -> Steps[Outcome, Malformed]:
    project = PurePosixPath(context.project.resolve().as_posix())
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


def core_library(report: Report, *, libraries: OrderedSet[str]) -> bool:
    return (
        report.package in libraries
        and report.library
        and not report.target.test
    )


def host_capabilities(context: Context, *, libraries: Iterable[str]) -> Verdict:
    names = FrozenOrderedSet(libraries)
    match analysed(context):
        case Err(error):
            return undecoded(context, check=CHECK, error=error)
        case Ok(Verdict() as verdict):
            return verdict
        case Ok(FrozenList() as reports):
            chosen = FrozenList(
                row for row in reports if core_library(row, libraries=names)
            )
            missing = names - FrozenOrderedSet(row.package for row in chosen)
            if missing:
                return failed(
                    f"missing resolved core library evidence for {', '.join(missing)}"
                )
            return reported(context, reports=chosen, rules=(HOST,))
        case _:
            return failed("resolved analysis returned an invalid report")


def source_paths() -> FrozenList[str]:
    return FrozenList((
        (Path(__file__).resolve().parents[1] / SOURCES).as_posix(),
        Path(__file__).resolve().as_posix(),
        (
            Path(__file__).resolve().parents[1] / "rules" / "resolved.py"
        ).as_posix(),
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


def run_inventory(
    *, project: Path, output: Path, home: Path, pins: Pins
) -> int:
    root = project.resolve()
    logs = output.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    context = Context(
        project=root,
        standards=home,
        pins=pins,
        snapshot=worktree(root),
        logs=logs,
        tools=SUBPROCESSES,
        environment=FrozenOrderedDict.of(os.environ),
    )
    match analysed(context, inventory=True):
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
