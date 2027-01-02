import os
from enum import Enum
from functools import partial
from importlib import resources
from os import fdopen
from pathlib import Path, PurePosixPath
from secrets import randbits
from tempfile import mkstemp
from typing import Final, Never, NotRequired, Protocol, TypedDict, final
lazy from collections.abc import Iterable, Iterator

import std.effect
import std.files
import std.result
from checks.base.exceptions import FLAKY
from checks.base.git_index import listed
from checks.base.pins import PinName
from checks.base.schema import Records, decoded
from checks.base.values import (
    Failed,
    Finding,
    Outcome,
    Passed,
    Reason,
    Skipped,
    Verdict,
)
from checks.languages import metrics, policies, scanning
from checks.languages.checkout import written_in
from checks.languages.judging import (
    checkers_of,
    exceptions_at,
    readable,
    readable_texts,
    ruled,
    undecoded,
)
from checks.languages.repository import repository_checks
from checks.languages.tools import logged_text
from checks.plan.command_checks import NamedPackages
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Command,
    JobAllocation,
    Launches,
    ProgramLookup,
    Rule,
    Toolchain,
    Whole,
)
from checks.plan.package import Package
from checks.plan.skills import Teaching
from checks.plan.tools import Availability, Tool
from checks.plan.units import nearest
from checks.plan.verdicts import FAILED, NOT_STARTED, exited
from checks.rules.repository.drift import Configuration
from checks.runtime import schemas
from checks.runtime.cache import cache_root
from checks.runtime.markup import decode_xml
from checks.runtime.process import appended, captured, invoked, kept
from checks.runtime.runner import defer, log_of
from librarian.core.digests import content_digest
from std import blocking
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.consumers import grouped
from std.files import allocate_directory
from std.record import amend, record, to
from std.result import Err, Ok, Result, Steps, catching, collected, do, raised
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.markup import XmlElement
lazy from checks.plan.declaration import Context
lazy from std.collections import OrderedMapping, OrderedSet

import standards_rust.rules.cargo
from standards_rust.languages import profiles, resolved_rules
from standards_rust.languages.manifests import described
from standards_rust.languages.payloads import (
    DECODERS,
    decode_clippy,
    decode_manifest,
    decode_mutants,
    decode_mutation_report,
    decode_nextest_list,
    staged,
)
from standards_rust.languages.units import (
    API,
    CLIPPY_CONFIGS,
    CORE,
    CRATES,
    FORMAT,
    LINT,
    RUSTFMT_CONFIGS,
)
from standards_rust.rules import (
    api,
    cargo_commands,
    core_crates,
    determinism,
    drift,
    evidence,
    layering,
    resolved,
    scip,
    serde,
    serde_labels,
    syntax,
    unused_public,
)
from standards_rust.rules.attribution import (
    Evidence,
    analysis_findings,
    built_packages,
    failed_or_unreached,
    passed,
    unfinished,
)
from standards_rust.rules.cargo import (
    CARGO_RECORD,
    CargoDependency,
    MetadataPayload,
    PackagePayload,
    cargo_records,
    cargo_wanted,
    metadata_from,
    owner,
    package_roots,
    unpublished_libraries,
    workspace,
)
from standards_rust.rules.cargo_commands import (
    MUTATED,
    NEXTEST,
    PROPTEST_EXPLORE,
    PROPTEST_GATE,
    PROPTEST_SEED,
    SourceLocation,
    install_fix,
    library_file,
    mutants_flags,
    sources_below,
    wraps_sccache,
)
from standards_rust.rules.catalog import UNUSED_PUBLIC, allowed_macro
from standards_rust.rules.clippy import ClippyScope, rendered
from standards_rust.rules.config import (
    BANS,
    NO_LINTS,
    CargoInheritance,
    CargoManifest,
    declares_lints,
    fragment_lints,
    match_advice,
    nextest_config,
)
from standards_rust.rules.drift import (
    RUST,
    rust_drift,
    rust_sources,
    rust_wanted,
)
from standards_rust.rules.evidence import (
    MutantsRun,
    NextestRun,
    flaky_run,
    mutation_run,
    nextest_run,
)
from standards_rust.rules.policy import suppressions
from standards_rust.rules.public_items import public_wanted, read_public
from standards_rust.rules.sources import RUST_CODE, parse
from standards_rust.rules.tool_output import (
    clippy_findings,
    compiler_messages,
    rendered_messages,
)
from standards_rust.rules.unused_public import NO_CARGO, rooted_libraries
from standards_rust.rules.verdicts import (
    RunCompletion,
    libraries_of,
    library_verdicts,
    nextest_verdict,
    unstarted,
)
lazy from standards_rust.rules.cargo import (
    Artifact,
    CargoMetadata,
    CompilerMessage,
)
lazy from standards_rust.rules.layering import Layers

SCCACHE_SOCKET_PARENT: Final = Path("/") / "tmp"
PACKAGE: Final = resources.files("standards_rust")
HOME: Final = Path(str(PACKAGE))
CONFIG: Final = HOME / drift.CONFIG
CARGO_FRAGMENT: Final = (HOME / drift.CARGO_FRAGMENT).as_posix()
CLIPPY_STANDARD: Final = (HOME / drift.CLIPPY_STANDARD).as_posix()

STANDARD_POLICY: Final = policies.Standard(
    configuration=amend(RUST, to(Configuration, home=HOME.as_posix())),
    drift=rust_drift,
    wanted=rust_wanted,
    parse=parse,
    findings=rust_sources,
    suppressions=suppressions,
    decoders=DECODERS,
)

NO_EXTRA: Final = FrozenOrderedDict[str, str]()


MANIFEST: Final = PurePosixPath("Cargo.toml")
PROJECT_ROOT: Final = PurePosixPath()
NO_FINDINGS: Final = FrozenList[Finding]()
CORE_TARGET: Final = "wasm32v1-none"
UNINSTALLED: Final = "may not be installed"
TOOLCHAINS: Final = FrozenList("rust-toolchain", "rust-toolchain.toml")
RUST_PIN: Final = "RUST"
RUST_TOOLCHAIN: Final = Tool(
    pin=RUST_PIN,
    version=FrozenList("rustup", "which", "--toolchain", "{}", "rust-analyzer"),
)
INDEX: Final = "index.scip"
INDEX_SETTINGS: Final = '{"cfg": {"setTest": false}}\n'
MUTANTS: Final = "cargo-mutants"
MACHETE: Final = "cargo-machete"
TESTER: Final = f"cargo-{NEXTEST}"
PASSED: Final = Verdict(status=Passed())
RULES_CONFIG: Final = CONFIG / "rules/sgconfig.yml"
RULES_CORE_CONFIG: Final = CONFIG / "rules-core/sgconfig.yml"


def cargo(pin: PinName, *, command: str) -> Tool:
    return Tool(
        pin=pin,
        version=FrozenList("cargo", command, "--version"),
    )


def rust_tools(project: Path) -> FrozenList[Tool]:
    owned = any((project / name).exists() for name in TOOLCHAINS)
    return FrozenList(
        *(() if owned else (RUST_TOOLCHAIN,)),
        cargo("NEXTEST", command="nextest"),
        Tool(
            pin="SCCACHE",
            availability=Availability.IF_INSTALLED,
            version=FrozenList("sccache", "--version"),
        ),
        cargo("CARGO_MUTANTS", command="mutants"),
        cargo("CARGO_MACHETE", command="machete"),
        metrics.SCC,
    )


def tools(
    _standards: str,
    *,
    project: str,
) -> Result[FrozenList[Tool], Malformed]:
    root = Path(project)
    return Ok(rust_tools(root))


def existing(context: Context, *, names: Iterable[str]) -> str | None:
    project: Path = context.project
    return next((name for name in names if (project / name).exists()), None)


def uninstalled(context: Context, *, program: str) -> Verdict:
    fix = install_fix(
        program,
        tools=rust_tools(context.project),
        pins=context.pins,
    )
    return Verdict(
        status=Skipped(reason=Reason(text=f"{program} not installed", fix=fix)),
    )


def installed(context: Context, *programs: str) -> Verdict | None:
    absent = (
        program
        for program in ("cargo", *programs)
        if context.tools.locate(
            ProgramLookup(program=program, environment=context.environment),
        )
        is None
    )
    return next(
        (uninstalled(context, program=program) for program in absent),
        None,
    )


def cargo_of(context: Context) -> FrozenList[str]:
    if existing(context, names=TOOLCHAINS):
        return FrozenList("cargo")
    return FrozenList("cargo", f"+{context.pins.RUST}")


def toolchain(context: Context) -> str:
    if existing(context, names=TOOLCHAINS):
        return ""
    return f"{RUST_PIN}={context.pins.RUST}"


@std.effect.do
def environment(
    context: Context,
    *,
    extra: OrderedMapping[str, str] = NO_EXTRA,
) -> std.effect.Steps[FrozenOrderedDict[str, str], Never]:
    current = context.environment
    if (
        not wraps_sccache(current)
        or context.tools.locate(
            ProgramLookup(program="sccache", environment=current),
        )
        is None
    ):
        return FrozenOrderedDict.of_pairs(extra.items())
    scratch = sccache_scratch(context)
    if not (yield from sccache_ready(context, scratch=scratch)):
        return FrozenOrderedDict.of_pairs(extra.items())
    return FrozenOrderedDict.of({
        **scratch,
        "RUSTC_WRAPPER": "sccache",
        **extra,
    })


@std.effect.effect
async def sccache_ready(
    context: Context,
    *,
    scratch: OrderedMapping[str, str],
) -> Ok[bool]:
    socket = context.environment.get("SCCACHE_SERVER_UDS")
    if not socket or os.name == "nt":
        return Ok(True)
    folder = (
        cache_root(context.environment)
        / "sccache"
        / content_digest(socket.encode())
    )
    raised(await (folder >> std.files.ensured_directory))
    guard = std.files.locked[(folder / "0") >> std.files.exclusive()]
    work = guard(sccache_started(context, scratch=scratch))
    return Ok(raised(await work))


@std.effect.do
def sccache_started(
    context: Context,
    *,
    scratch: OrderedMapping[str, str],
) -> std.effect.Steps[bool, Never]:
    running = yield from sccache_running(context, scratch=scratch)
    return (
        running
        or (
            yield from invoked(
                context, argv=("sccache", "--start-server"), env=scratch
            )
        ).status
        == 0
    )


def sccache_scratch(context: Context) -> FrozenOrderedDict[str, str]:
    if os.name != "nt":
        return FrozenOrderedDict.of({
            "TMPDIR": SCCACHE_SOCKET_PARENT.as_posix()
        })
    folder = cache_root(context.environment).absolute() / "sccache" / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    return FrozenOrderedDict.of({"TEMP": str(folder), "TMP": str(folder)})


@std.effect.do
def sccache_running(
    context: Context,
    *,
    scratch: OrderedMapping[str, str],
) -> std.effect.Steps[bool, Never]:
    found = yield from invoked(
        context,
        argv=("sccache", "--show-stats", "--stats-format", "json"),
        env=scratch,
    )
    mode = schemas.decode_table(found.stdout.decode(errors="replace"))
    return (
        found.status == 0
        and isinstance(mode, Ok)
        and mode.value.get("effective_cache_mode") is not None
    )


def metadata_of(context: Context) -> Result[CargoMetadata, Malformed]:
    return standards_rust.rules.cargo.metadata_of(
        described(context.project, environment=context.environment),
    )


def layers(context: Context) -> Layers:
    return layering.layered(
        described(context.project, environment=context.environment),
    )


def rustfmt(context: Context, *, flags: Iterable[str] = ()) -> Command:
    options = (
        ()
        if existing(context, names=RUSTFMT_CONFIGS)
        else (
            "--",
            "--config-path",
            (CONFIG / "rustfmt.toml").as_posix(),
        )
    )
    return Command(
        argv=FrozenList(*cargo_of(context), "fmt", *flags, *options),
    )


TRIALS: Final = "STANDARDS_TRIAL_PROFILES"
FORMAT_TRIAL: Final = "rust-format"
TOOLCHAIN_FILE: Final = "rust-toolchain.toml"


def format_recipe(context: Context) -> str | None:
    trials = context.environment.get(TRIALS, "").split(",")
    return (
        TOOLCHAIN_FILE
        if FORMAT_TRIAL in trials
        and existing(context, names=(TOOLCHAIN_FILE,)) is not None
        else None
    )


def standard_unless(
    context: Context,
    *,
    names: Iterable[str],
    name: str,
) -> FrozenList[str]:
    if existing(context, names=names):
        return FrozenList()
    return FrozenList((CONFIG / name).as_posix())


def lint_standards(context: Context) -> Iterator[str]:
    config = existing(context, names=CLIPPY_CONFIGS)
    return map(
        Path.as_posix,
        (
            Path(CARGO_FRAGMENT),
            Path(CLIPPY_STANDARD),
            *((context.project / config,) if config else ()),
        ),
    )


def manifest_text(text: str | None) -> Result[CargoManifest, Malformed]:
    return decode_manifest(text or "")


@do
def lints(
    context: Context,
    *,
    member: PurePosixPath = PROJECT_ROOT,
) -> Steps[FrozenList[str], Malformed]:
    fragment = yield from text_at(Path(CARGO_FRAGMENT))
    standard = yield from manifest_text(fragment)
    source = yield from readable(context.project, path=MANIFEST)
    root = yield from manifest_text(source)
    package_text = yield from readable(context.project, path=member / MANIFEST)
    package = yield from manifest_text(package_text)
    if not (declares_lints(root) or declares_lints(package)):
        return fragment_lints(standard)
    own = package.lints
    inherited = root.workspace.lints if root.workspace is not None else None
    effective = (
        inherited
        if own is not None and own.inheritance is CargoInheritance.WORKSPACE
        else own
    )
    advice = match_advice(
        effective or NO_LINTS, standard=standard.lints or NO_LINTS
    )
    return FrozenList(*BANS, *advice)


def text_at(path: Path) -> Result[str | None, Malformed]:
    return readable(path.parent, path=PurePosixPath(path.name))


def rewritten(target: Path, *, data: bytes) -> None:
    if target.is_file() and target.read_bytes() == data:
        return
    handle, work = mkstemp(dir=target.parent, prefix=".", suffix=".toml")
    with fdopen(handle, "wb") as written:
        _ = written.write(data)
    _ = Path(work).replace(target)


@do
def configured(
    context: Context,
    *,
    scope: ClippyScope,
    base: Path | None,
) -> Steps[Path, Malformed]:
    standard = Path(CLIPPY_STANDARD)
    base_text = (yield from text_at(base)) if base is not None else None
    based = yield from decode_clippy(base_text or "")
    standard_text = yield from text_at(standard)
    wanted = yield from decode_clippy(standard_text or "")
    config = rendered(based, standard=wanted, scope=scope).encode()
    checkout = content_digest(context.project.resolve().as_posix().encode())
    folder = (
        cache_root(context.environment)
        / "clippy"
        / checkout
        / scope.value
        / content_digest(config)
    )
    folder.mkdir(parents=True, exist_ok=True)
    rewritten(folder / "clippy.toml", data=config)
    return folder


def clippy_config(context: Context, *, member: PurePosixPath) -> Path | None:
    project: Path = context.project
    folder = project / member
    boundary = (
        context.snapshot.value.root
        if isinstance(context.snapshot, Ok)
        else project
    )
    return next(
        (
            candidate
            for parent in (folder, *folder.parents)
            if parent.is_relative_to(boundary)
            for name in CLIPPY_CONFIGS
            if (candidate := parent / name).is_file()
        ),
        None,
    )


def cargo_known(text: str | None) -> Records:
    return staged(partial(cargo_wanted, text or ""))


def junit_report(context: Context, *, check: str) -> XmlElement | None:
    junit: Path = context.logs / f"{check}.junit.xml"
    if not junit.is_file():
        return None
    found = decode_xml(logged_text(junit))
    return found.value if isinstance(found, Ok) else None


def credited(
    context: Context,
    *,
    check: str,
    selected: OrderedSequence[str],
    checked: Verdict | None = None,
    undocumented: Iterable[str] = (),
) -> FrozenOrderedSet[str]:
    metadata = metadata_of(context)
    match metadata:
        case Err():
            return FrozenOrderedSet()
        case _:
            pass
    built = logged_text(context.logs / f"{check}.jsonl")
    evidence = Evidence(
        built=built,
        records=cargo_known(built),
        findings=analysis_findings(checked),
        tests=junit_report(context, check=check),
        undocumented=FrozenList.of(undocumented),
    )
    found = passed(
        check,
        status="1",
        evidence=evidence,
        selected=selected,
        metadata=metadata.value,
    )
    return found.value if isinstance(found, Ok) else FrozenOrderedSet()


CLIPPY_UNRUN: Final = Reason(text="Clippy could not verify this crate")


def lint_unrun(
    context: Context,
    *,
    packages: OrderedSequence[standards_rust.rules.cargo.Package],
    verified: OrderedSet[str],
    findings: Iterable[Finding],
) -> Iterator[tuple[str, Reason]]:
    snapshot = context.snapshot
    match snapshot:
        case Err():
            return
        case _:
            pass
    diagnosed = FrozenOrderedSet.of(finding.path for finding in findings)
    unverified = FrozenOrderedSet.of(
        package for package in packages if package.name not in verified
    )
    yield from (
        (snapshot.value.prefix + file.as_posix(), CLIPPY_UNRUN)
        for file in written_in(context, language="rust")
        if file not in diagnosed
        if owner(file, packages=packages) in unverified
    )


@std.effect.do
def linted(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    match (yield from lint_outcome(context, selected=selected).merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="lint", error=error)
            )
            return failure
        case checked:
            return checked


@std.effect.do
def lint_outcome(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Malformed]:
    metadata = yield from clippy_metadata(context)
    if metadata is None:
        return NO_CARGO
    packages = workspace(metadata)
    reports = yield from clippy_reports(
        context, scope=ClippyScope.LINT, packages=packages, root=metadata.root
    )
    if any(report.status == NOT_STARTED for report in reports):
        return NO_CARGO
    root = PurePosixPath(context.project)
    messages = FrozenList.of(
        message
        for report in reports
        for message in compiler_messages(report.records)
    )
    log = log_of(context, name="lint")
    yield from kept(
        std.files.Log(log), text=rendered_messages(messages).encode()
    )
    findings = clippy_findings(root, messages=messages)
    reached = yield from collected(
        clippy_reached(report, scope=ClippyScope.LINT, metadata=metadata)
        for report in reports
    )
    verified = FrozenOrderedSet.of(name for group in reached for name in group)
    reasons = FrozenOrderedSet.of(
        reason
        for report in reports
        if (reason := report.failure(log)) is not None
    )
    failed = any(report.status for report in reports)
    return Verdict(
        status=Failed(reason=next(iter(reasons), None)) if failed else Passed(),
        findings=FrozenList.of(findings),
        passed=FrozenOrderedSet.of(
            name for name in selected if name in verified
        )
        if failed
        else FrozenOrderedSet(),
        unrun=FrozenOrderedDict.of_pairs(
            lint_unrun(
                context, packages=packages, verified=verified, findings=findings
            )
        ),
    )


class ClippyDependency(TypedDict, extra_items=JsonValue):
    path: NotRequired[PurePosixPath | None]


class ClippyMember(TypedDict, extra_items=JsonValue):
    name: str
    manifest_path: str
    dependencies: FrozenList[ClippyDependency]


class ClippyWorkspace(TypedDict, extra_items=JsonValue):
    workspace_root: str
    packages: FrozenList[ClippyMember]


read_clippy_workspace: Final = schemas.unconverted(
    "json", payload=ClippyWorkspace
)


@std.effect.do
def clippy_metadata(
    context: Context,
) -> std.effect.Steps[CargoMetadata | None, Malformed]:
    described = yield from invoked(
        context,
        argv=(
            *cargo_of(context),
            "metadata",
            "--no-deps",
            "--format-version",
            "1",
        ),
    )
    if described.status == NOT_STARTED:
        return None
    if described.status:
        unavailable = yield from Err(
            Malformed(
                message=described.stderr.decode(errors="replace").strip()
                or f"cargo metadata exited with status {described.status}"
            )
        )
        return unavailable
    metadata = yield from read_clippy_workspace(
        described.stdout.decode(errors="replace")
    )
    return metadata_from(
        MetadataPayload(
            workspace_root=metadata.get("workspace_root"),
            packages=FrozenList.of(
                PackagePayload(
                    name=member.get("name"),
                    manifest_path=PurePosixPath(member.get("manifest_path")),
                    dependencies=FrozenList.of(
                        CargoDependency(path=path)
                        for dependency in member.get("dependencies")
                        if (path := dependency.get("path")) is not None
                    ),
                )
                for member in metadata.get("packages")
            ),
        )
    )


@final
@record
class ClippyInvocation:
    config: Path
    flags: FrozenList[str]


@final
@record
class ClippyBatch:
    invocation: ClippyInvocation
    packages: FrozenList[str] = FrozenList()


@do
def clippy_invocation(
    context: Context,
    *,
    scope: ClippyScope,
    member: PurePosixPath,
) -> Steps[ClippyInvocation, Malformed]:
    folder = yield from configured(
        context, scope=scope, base=clippy_config(context, member=member)
    )
    flags = (
        (yield from lints(context, member=member))
        if scope is ClippyScope.LINT
        else FrozenList("--cap-lints", "warn")
    )
    return ClippyInvocation(config=folder, flags=flags)


@do
def clippy_batches(
    context: Context,
    *,
    scope: ClippyScope,
    packages: OrderedSequence[standards_rust.rules.cargo.Package],
) -> Steps[FrozenList[ClippyBatch], Malformed]:
    if not packages:
        default = yield from clippy_invocation(
            context, scope=scope, member=PurePosixPath()
        )
        return FrozenList(ClippyBatch(invocation=default))
    invocations = yield from collected(
        named_invocation(context, scope=scope, package=package)
        for package in packages
    )
    return FrozenList.of(
        ClippyBatch(
            invocation=invocation,
            packages=FrozenList.of(name for name, _ in members),
        )
        for invocation, members in (
            invocations ^ grouped(by=batch_invocation)
        ).items()
    )


@do
def named_invocation(
    context: Context,
    *,
    scope: ClippyScope,
    package: standards_rust.rules.cargo.Package,
) -> Steps[tuple[str, ClippyInvocation], Malformed]:
    invocation = yield from clippy_invocation(
        context, scope=scope, member=package.path
    )
    return package.name, invocation


def batch_invocation(pair: tuple[str, ClippyInvocation]) -> ClippyInvocation:
    _, invocation = pair
    return invocation


@final
@record
class ClippyReport:
    packages: FrozenList[str]
    status: int
    text: str
    records: FrozenList[Artifact | CompilerMessage]
    completion: RunCompletion

    def failure(self, log: Path) -> Reason | None:
        if self.completion is RunCompletion.COMPLETE:
            return None
        return Reason(
            text=f"cargo clippy did not complete (status {self.status}); see {log.name}"
        )


def build_finished(text: str, *, records: Records) -> bool:
    return any(
        isinstance(
            found := decoded(records, schema=CARGO_RECORD, source=line), Ok
        )
        and found.value.reason == "build-finished"
        for line in text.splitlines()
    )


@std.effect.do
def clippy_reports(
    context: Context,
    *,
    scope: ClippyScope,
    packages: OrderedSequence[standards_rust.rules.cargo.Package],
    root: PurePosixPath,
) -> std.effect.Steps[FrozenList[ClippyReport], Malformed]:
    workspace_context = amend(context, to(Context, project=Path(root)))
    batches = yield from clippy_batches(
        workspace_context, scope=scope, packages=packages
    )
    env = yield from environment(context)
    reports = yield from std.effect.collected(
        (
            run_clippy(
                context,
                scope=scope,
                batch=batch,
                report=ClippyOutput(
                    json=context.logs
                    / (
                        f"{scope.value}.{number}.jsonl"
                        if number
                        else f"{scope.value}.jsonl"
                    ),
                    env=env,
                    selection=ClippySelection.WORKSPACE
                    if len(batches) == 1 and scope is ClippyScope.LINT
                    else ClippySelection.PACKAGES,
                ),
            )
            for number, batch in enumerate(batches)
        ),
        at_once=1,
    )
    return reports


class ClippySelection(Enum):
    WORKSPACE = "workspace"
    PACKAGES = "packages"


@final
@record
class ClippyOutput:
    json: Path
    env: FrozenOrderedDict[str, str]
    selection: ClippySelection


@std.effect.do
def run_clippy(
    context: Context,
    *,
    scope: ClippyScope,
    batch: ClippyBatch,
    report: ClippyOutput,
) -> std.effect.Steps[ClippyReport, Malformed]:
    packages = (
        ("--workspace",)
        if report.selection is ClippySelection.WORKSPACE
        else FrozenList.of(
            word for name in batch.packages for word in ("-p", name)
        )
    )
    target = (
        ("--all-targets",)
        if scope is ClippyScope.LINT
        else ("--lib", "--target", CORE_TARGET, "--all-features")
    )
    status = yield from captured(
        context,
        argv=(
            *cargo_of(context),
            "clippy",
            "--keep-going",
            *target,
            *packages,
            "--no-deps",
            "--message-format=json",
            "--",
            *batch.invocation.flags,
        ),
        output=report.json,
        log=log_of(context, name=scope.value),
        env=FrozenOrderedDict.of({
            **report.env,
            "CLIPPY_CONF_DIR": batch.invocation.config.as_posix(),
        }),
    )
    emitted = logged_text(report.json)
    known = cargo_known(emitted)
    found = yield from cargo_records(emitted, records=known)
    finished = status == 0 or (
        status > 0 and build_finished(emitted, records=known)
    )
    return ClippyReport(
        packages=batch.packages,
        status=status,
        text=emitted,
        records=found,
        completion=RunCompletion.COMPLETE
        if finished
        else RunCompletion.INCOMPLETE,
    )


@do
def clippy_reached(
    report: ClippyReport,
    *,
    scope: ClippyScope,
    metadata: CargoMetadata,
    findings: OrderedSequence[Finding] = NO_FINDINGS,
) -> Steps[OrderedSequence[str], Malformed]:
    packages = workspace(metadata)
    built = built_packages(
        report.records, packages=packages, root=metadata.root
    )
    selected = FrozenList.of(name for name in report.packages if name in built)
    if report.status == 0 and not findings:
        return selected
    if report.completion is RunCompletion.INCOMPLETE:
        return FrozenList()
    failed = yield from failed_or_unreached(
        scope.value,
        metadata=metadata,
        evidence=Evidence(
            built=report.text,
            records=cargo_known(report.text),
            findings=FrozenList.of(findings),
        ),
    )
    return (
        FrozenList.of(name for name in selected if name not in failed)
        if failed is not None
        else FrozenList()
    )


def outcome_of(
    context: Context,
    *,
    check: str,
    checked: Verdict,
    selected: OrderedSequence[str],
    completed: RunCompletion,
) -> Verdict:
    if completed is RunCompletion.COMPLETE:
        match checked.status:
            case Passed():
                return checked
            case _:
                pass
    return batch_failed(
        context,
        check=check,
        checked=checked,
        selected=selected,
    )


def batch_failed(
    context: Context,
    *,
    check: str,
    checked: Verdict,
    selected: OrderedSequence[str],
    undocumented: Iterable[str] = (),
) -> Verdict:
    return Verdict(
        status=Failed(),
        findings=checked.findings,
        passed=credited(
            context,
            check=check,
            selected=selected,
            checked=checked,
            undocumented=undocumented,
        ),
    )


def targeted(log: Path, *, status: int) -> Verdict | None:
    fix = f"rustup target add {CORE_TARGET}"
    if not status or UNINSTALLED not in logged_text(log):
        return None
    with log.open("ab") as written:
        _ = written.write(f"{fix}\n".encode())
    missing = f"the {CORE_TARGET} target {UNINSTALLED}"
    return Verdict(status=Failed(reason=Reason(text=missing, fix=fix)))


@std.effect.do
def cored(
    context: Context,
    *,
    libraries: Iterable[str],
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    match (
        yield from cored_outcome(
            context, libraries=FrozenOrderedSet.of(libraries), selected=selected
        ).merged()
    ):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="core", error=error)
            )
            return failure
        case checked:
            return checked


@std.effect.do
def cored_outcome(
    context: Context,
    *,
    libraries: OrderedSet[str],
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Malformed]:
    metadata = yield from clippy_metadata(context)
    if metadata is None:
        return NO_CARGO
    packages = FrozenList.of(
        package for package in workspace(metadata) if package.name in libraries
    )
    reports = yield from clippy_reports(
        context, scope=ClippyScope.CORE, packages=packages, root=metadata.root
    )
    if any(report.status == NOT_STARTED for report in reports):
        return NO_CARGO
    stopped = next((report.status for report in reports if report.status), 0)
    if untargeted := targeted(log_of(context, name="core"), status=stopped):
        return untargeted
    completed = RunCompletion.INCOMPLETE if stopped else RunCompletion.COMPLETE
    diagnostics = "\n".join(report.text for report in reports)
    tracked = listed(context.snapshot, globs=("*",))
    checked = yield from (
        context
        >> ruled(
            check="core",
            judge=partial(
                core_outcome,
                context,
                diagnostics=diagnostics,
                tracked=tracked,
                completed=completed,
            ),
        )
    )
    match checked.status:
        case Failed(reason=Reason()):
            return checked
        case _:
            pass
    verified = yield from core_reached(
        reports, metadata=metadata, findings=checked.findings
    )
    unrun = FrozenOrderedDict.of_pairs(
        lint_unrun(
            context,
            packages=packages,
            verified=verified,
            findings=checked.findings,
        )
    )
    match checked.status:
        case Passed() if not stopped:
            return amend(checked, to(Verdict, unrun=unrun))
        case _:
            return amend(
                checked,
                to(
                    Verdict,
                    status=Failed(),
                    passed=FrozenOrderedSet.of(
                        name for name in selected if name in verified
                    ),
                    unrun=unrun,
                ),
            )


@do
def core_reached(
    reports: Iterable[ClippyReport],
    *,
    metadata: CargoMetadata,
    findings: OrderedSequence[Finding],
) -> Steps[OrderedSet[str], Malformed]:
    reached = yield from collected(
        clippy_reached(
            report, scope=ClippyScope.CORE, metadata=metadata, findings=findings
        )
        for report in reports
    )
    return FrozenOrderedSet.of(name for group in reached for name in group)


@do
def core_outcome(
    context: Context,
    *,
    diagnostics: str,
    tracked: OrderedSequence[PurePosixPath],
    completed: RunCompletion,
) -> Steps[Outcome, Malformed]:
    root = context.project
    metadata = yield from metadata_of(context)
    ran = core_crates.CoreRun(
        metadata=metadata,
        diagnostics=diagnostics,
        completed=completed,
        records=cargo_known(diagnostics),
    )
    libraries = core_crates.libraries(metadata)
    sources = yield from readable_texts(
        root,
        paths=core_crates.sources_of(libraries, files=tracked),
    )
    exceptions = yield from exceptions_at(root)
    outcome = yield from core_crates.run(
        ran,
        found=libraries,
        files=tracked,
        sources=sources,
        exceptions=exceptions,
    )
    return outcome


@do
def api_of(
    context: Context,
    *,
    built: OrderedSequence[str],
    completed: RunCompletion,
) -> Steps[Outcome, Malformed]:
    root = context.project
    metadata = yield from metadata_of(context)
    documents = api.documents(metadata, packages=built)
    found = yield from readable_texts(root, paths=documents)
    sources = FrozenList.of(found.get(document) for document in documents)
    exceptions = yield from exceptions_at(root)
    records = staged(partial(api.wanted, sources))
    outcome = yield from api.run(
        sources,
        exceptions=exceptions,
        records=records,
        completed=completed,
    )
    return outcome


@std.effect.do
def documented(
    context: Context,
    *,
    environ: OrderedMapping[str, str],
    library: str,
    check: str,
) -> std.effect.Steps[tuple[str, int], Never]:
    log: Path = log_of(context, name=check)
    status = yield from appended(
        context,
        argv=(
            *cargo_of(context),
            "rustdoc",
            "-q",
            "--lib",
            "-p",
            library,
            "--",
            "-Zunstable-options",
            "--output-format",
            "json",
            "--document-hidden-items",
        ),
        log=log,
        env=environ,
    )
    if status and status != NOT_STARTED:
        yield from kept(
            std.files.Log(log),
            text=f"error: could not document `{library}`\n".encode(),
        )
    return library, status


@std.effect.do
def apis(
    context: Context,
    *,
    libraries: OrderedSequence[str],
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    statuses = yield from public_documents(
        context, libraries=libraries, check="api"
    )
    if NOT_STARTED in statuses.values():
        return NO_CARGO
    built = FrozenList.of(
        name for name, status in statuses.items() if not status
    )
    completed = (
        RunCompletion.COMPLETE
        if len(built) == len(libraries)
        else RunCompletion.INCOMPLETE
    )
    if not built:
        return outcome_of(
            context,
            check="api",
            checked=Verdict(status=Failed()),
            selected=selected,
            completed=RunCompletion.INCOMPLETE,
        )
    checked = yield from (
        context
        >> ruled(
            check="api",
            judge=partial(api_of, context, built=built, completed=completed),
        )
    )
    undocumented = FrozenList.of(unfinished(statuses))
    if not undocumented:
        match checked.status:
            case Passed():
                return checked
            case _:
                pass
    return batch_failed(
        context,
        check="api",
        checked=checked,
        selected=selected,
        undocumented=undocumented,
    )


def nextest_settings(
    context: Context,
    *,
    junit: Path,
    exceptions: Exceptions,
) -> Path:
    config: Path = context.logs / "nextest.toml"
    _ = config.write_bytes(
        nextest_config(exceptions, junit=junit.as_posix()).encode(),
    )
    return config


@std.effect.do
def listed_flaky(
    context: Context,
    *,
    check: str,
    config: Path,
    globs: Iterable[str],
) -> std.effect.Steps[Verdict, Never]:
    junit = context.logs / f"{check}.junit.xml"
    reports = FrozenList.of(
        (glob, context.logs / f"flaky-{index}.json")
        for index, glob in enumerate(globs)
    )
    for glob, report in reports:
        if (
            yield from captured(
                context,
                argv=(
                    *cargo_of(context),
                    "nextest",
                    "list",
                    "--workspace",
                    "--run-ignored",
                    "all",
                    "--ignore-default-filter",
                    "--tool-config-file",
                    f"standards:{config.as_posix()}",
                    "--message-format",
                    "json",
                    "-E",
                    f"test(#{glob})",
                ),
                output=report,
                log=log_of(context, name=check),
                env=(yield from environment(context)),
            )
        ):
            return Verdict(status=Failed())
    verdict = yield from (
        context
        >> ruled(
            check=check,
            judge=partial(flaked, context, junit=junit, reports=reports),
        )
    )
    return verdict


@do
def flaked(
    context: Context,
    *,
    junit: Path,
    reports: Iterable[tuple[str, Path]],
) -> Steps[Outcome, Malformed]:
    root = context.project
    paths = FrozenList.of(reports)
    sources = yield from readable_texts(
        root,
        paths=(path for _, path in paths),
    )
    listings = FrozenOrderedDict.of_pairs(
        (glob, decode_nextest_list(sources.get(path) or ""))
        for glob, path in paths
    )
    source = yield from readable(root, path=junit)
    report = yield from decode_xml(source or "")
    exceptions = yield from exceptions_at(root)
    outcome = yield from flaky_run(
        report,
        listings=listings,
        exceptions=exceptions,
    )
    return outcome


@blocking.step
@std.result.do
def junit_document(
    root: Path,
    *,
    junit: Path,
) -> std.result.Steps[NextestRun, Malformed]:
    text = yield from readable(root, path=junit)
    run = yield from nextest_document(text)
    return run


@std.result.do
def nextest_document(
    source: str | None,
) -> std.result.Steps[NextestRun, Malformed]:
    if source is None:
        return NextestRun()
    document = yield from decode_xml(source)
    return nextest_run(document)


@std.effect.do
def junit_run(
    context: Context,
    *,
    check: str,
    junit: Path,
) -> std.effect.Steps[NextestRun, Verdict]:
    document = context.project >> junit_document(junit=junit)
    match (yield from document.merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check=check, error=error)
            )
            stop = yield from Err(failure)
            return stop
        case run:
            return run


@std.effect.do
def nextested(
    context: Context,
    *,
    check: str,
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    absent = installed(context, TESTER)
    if absent is not None:
        return absent
    junit: Path = context.logs / f"{check}.junit.xml"
    junit.unlink(missing_ok=True)
    match exceptions_at(context.project):
        case Err(error):
            failure = yield from (
                context >> undecoded(check=check, error=error)
            )
            return failure
        case loaded:
            excepted = loaded.value
    flaky = excepted.paths(FLAKY)
    globs = FrozenOrderedSet.of(map(str, flaky))
    config = nextest_settings(context, junit=junit, exceptions=excepted)
    status = yield from appended(
        context,
        argv=(
            *cargo_commands.nextest_argv(
                cargo_of(context),
                selected=selected,
                config=config.as_posix(),
            ),
            "--test-threads",
            str(context.jobs),
        ),
        log=log_of(context, name=check),
        env=(yield from environment(context, extra=PROPTEST_GATE)),
    )
    if status == NOT_STARTED:
        return NO_CARGO
    match (yield from junit_run(context, check=check, junit=junit).merged()):
        case Verdict() as verdict:
            return verdict
        case run:
            pass
    if status:
        return Verdict(
            status=Failed(),
            findings=run.findings,
            passed=credited(context, check=check, selected=selected),
        )
    stale = (
        (
            yield from listed_flaky(
                context, check=check, config=config, globs=globs
            )
        )
        if globs
        else PASSED
    )
    return nextest_verdict(run.findings, stale=stale, stability=run.stability)


@std.effect.do
def doctested(context: Context) -> std.effect.Steps[Verdict, Never]:
    status = yield from appended(
        context,
        argv=(
            *cargo_of(context),
            "test",
            "--doc",
            "--quiet",
            "--",
            f"--test-threads={context.jobs}",
        ),
        log=log_of(context, name="doctest"),
        env=(yield from environment(context, extra=PROPTEST_GATE)),
    )
    return exited(status, missing=NO_CARGO)


@catching(OSError)
def listed_children(folder: Path) -> FrozenList[Path]:
    return FrozenList.of(folder.iterdir())


def children_of(folder: Path) -> FrozenList[Path]:
    match listed_children(folder):
        case Ok(children):
            return children
        case _:
            return FrozenList()


def subfolders(child: Path) -> FrozenList[Path]:
    return FrozenList() if child.is_symlink() else children_of(child)


def holds_library(child: Path, *, location: SourceLocation) -> bool:
    inner = sources_below(child.name, location=location)
    return library_file(child.name, location=location) or any(
        holds_library(found, location=inner) for found in subfolders(child)
    )


def has_library(context: Context) -> bool:
    return any(
        holds_library(child, location=SourceLocation.OUTSIDE_SOURCE_TREE)
        for child in children_of(context.project)
        if child.name != "target"
    )


@do
def mutation_options(context: Context) -> Steps[FrozenList[str], Malformed]:
    project: Path = context.project
    if (project / ".cargo" / "mutants.toml").exists():
        return FrozenList()
    source = yield from readable(project, path=MANIFEST)
    return cargo_commands.mutation_options(
        (CONFIG / "mutants.toml").as_posix(),
        manifest=source,
    )


@do
def mutation_outcome(
    *,
    report: Path,
) -> Steps[Outcome, Malformed]:
    outcomes_path = report / "outcomes.json"
    mutants_path = report / "mutants.json"
    sources = yield from readable_texts(
        report, paths=(outcomes_path, mutants_path)
    )
    outcomes = sources.get(outcomes_path)
    outcome = yield from mutation_run(
        MutantsRun(
            mutants=decode_mutants(sources.get(mutants_path) or ""),
            outcomes=decode_mutation_report(outcomes)
            if outcomes is not None
            else None,
        ),
    )
    return outcome


@std.effect.do
def mutants_run(
    context: Context,
    *,
    options: Iterable[str],
    output: Path,
) -> std.effect.Steps[Verdict, Never]:
    log = log_of(context, name="mutation")
    environ = yield from environment(context, extra=PROPTEST_GATE)
    status = yield from appended(
        context,
        argv=(
            *cargo_of(context),
            "mutants",
            *options,
            "--jobs",
            str(context.jobs),
            "--output",
            output.as_posix(),
        ),
        log=log,
        env=environ,
    )
    if status == NOT_STARTED:
        return unstarted(logged_text(log))
    report = output / "mutants.out"
    if status not in MUTATED or not (report / "mutants.json").is_file():
        return FAILED
    verdict = yield from (
        context
        >> ruled(
            check="mutation", judge=partial(mutation_outcome, report=report)
        )
    )
    return verdict


@blocking.step
def selected_mutants(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> Result[FrozenList[str] | Verdict, Malformed]:
    absent = installed(context, MUTANTS, TESTER)
    if absent is not None:
        return Ok(absent)
    match mutation_options(context):
        case Ok(configured):
            return Ok(mutants_flags(configured, selected=selected))
        case failure:
            return failure


@std.effect.do
def mutated(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    match (
        yield from (context >> selected_mutants(selected=selected)).merged()
    ):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="mutation", error=error)
            )
            return failure
        case Verdict() as verdict:
            return verdict
        case options:
            pass
    match (
        yield from allocate_directory(
            prefix="mutation.", inside=context.logs
        ).merged()
    ):
        case OSError() as error:
            return Verdict(status=Failed(reason=Reason(text=str(error))))
        case output:
            measured = yield from mutants_run(
                context, options=options, output=output
            )
            return measured


@std.effect.do
def unused_dependencies(context: Context) -> std.effect.Steps[Verdict, Never]:
    absent = installed(context, MACHETE)
    if absent is not None:
        return absent
    log = log_of(context, name="unused-dependencies")
    status = yield from appended(
        context, argv=(*cargo_of(context), "machete"), log=log
    )
    if status == NOT_STARTED:
        return unstarted(logged_text(log))
    return Verdict(status=Passed() if status == 0 else Failed())


def analyzer_of(context: Context) -> Iterator[str]:
    return (
        word.replace("cargo", "rust-analyzer") for word in cargo_of(context)
    )


@std.effect.do
def indexed(
    context: Context,
    *,
    libraries: OrderedSequence[str],
) -> std.effect.Steps[int, Never]:
    if not libraries:
        return 0
    settings: Path = context.logs / "rust-analyzer.json"
    yield from kept(std.files.File(settings), text=INDEX_SETTINGS.encode())
    status = yield from appended(
        context,
        argv=(
            *analyzer_of(context),
            "scip",
            ".",
            "--config-path",
            settings.as_posix(),
            "--output",
            (context.logs / INDEX).as_posix(),
        ),
        log=log_of(context, name=UNUSED_PUBLIC),
        env=(yield from environment(context)),
    )

    return status


@std.effect.do
def public_documents(
    context: Context,
    *,
    libraries: Iterable[str],
    check: str,
) -> std.effect.Steps[FrozenOrderedDict[str, int], Never]:
    environ = yield from environment(context)
    tasks = (
        documented(context, environ=environ, library=library, check=check)
        for library in libraries
    )
    documents = yield from std.effect.collected(tasks, at_once=1)
    return FrozenOrderedDict.of_pairs(documents)


def scip_index(
    context: Context,
) -> Result[FrozenList[scip.Document], Malformed]:
    index: Path = context.logs / INDEX
    return scip.index(index.read_bytes())


@do
def public_of(
    context: Context,
    *,
    metadata: CargoMetadata,
    built: Iterable[str],
    completed: RunCompletion,
) -> Steps[Outcome, Malformed]:
    root = context.project

    def document_for(name: str) -> PurePosixPath | None:
        paths = api.documents(metadata, packages=(name,))
        return next(iter(paths), None)

    documents = FrozenOrderedDict.of_pairs(
        (name, document_for(name)) for name in built
    )
    found = yield from readable_texts(
        root,
        paths=(document for document in documents.values() if document),
    )
    sources: FrozenOrderedDict[str, str | None] = FrozenOrderedDict.of_pairs(
        (name, found.get(document) if document else None)
        for name, document in documents.items()
    )
    documents_text = FrozenList.of(sources.values())
    records = staged(partial(public_wanted, documents_text))
    index = yield from scip_index(context)
    publics = FrozenOrderedDict.of_pairs(
        (name, read_public(source, records=records))
        for name, source in sources.items()
    )
    libraries = yield from collected(
        Err(public.error)
        if isinstance(public, Err)
        else Ok((name, public.value))
        for name, public in publics.items()
    )
    roots = package_roots(metadata)
    placed = yield from rooted_libraries(libraries, roots=roots)
    indexed_sources = yield from readable_texts(
        root,
        paths=(document.path for document in index),
    )
    exceptions = yield from exceptions_at(root)
    return unused_public.run(
        unused_public.workspace(index, roots=roots, texts=indexed_sources),
        libraries=placed,
        exceptions=exceptions,
        completed=completed,
    )


@std.effect.do
def unused_public_items(context: Context) -> std.effect.Steps[Verdict, Never]:
    absent = installed(context)
    if absent is not None:
        return absent
    metadata = metadata_of(context)
    match metadata:
        case Err(error):
            failure = yield from (
                context >> undecoded(check=UNUSED_PUBLIC, error=error)
            )
            return failure
        case _:
            pass
    libraries = unpublished_libraries(metadata.value)
    statuses = yield from public_documents(
        context, libraries=libraries, check=UNUSED_PUBLIC
    )
    log = log_of(context, name=UNUSED_PUBLIC)
    stopped = unused_public.stopped(
        statuses,
        indexed=(yield from indexed(context, libraries=libraries)),
        log=logged_text(log),
    )
    if stopped is not None:
        return stopped
    built = FrozenList.of(name for name, code in statuses.items() if not code)
    checked = yield from (
        context
        >> ruled(
            check=UNUSED_PUBLIC,
            judge=partial(
                public_of,
                context,
                metadata=metadata.value,
                built=built,
                completed=RunCompletion.COMPLETE
                if len(built) == len(libraries)
                else RunCompletion.INCOMPLETE,
            ),
        )
    )
    return unused_public.settled(checked, statuses=statuses)


class LibraryStep(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        libraries: OrderedSequence[str],
        selected: OrderedSequence[str],
    ) -> std.effect.Effect[Verdict]: ...


RULES: Final[FrozenOrderedDict[str, Rule[LibraryStep]]] = FrozenOrderedDict.of({
    "core": Rule(
        judge=cored,
        units=CORE,
        shipped=FrozenList(CLIPPY_STANDARD),
    ),
    "api": Rule(judge=apis, units=API),
})


def rule_check(
    check: str,
    *,
    row: Rule[LibraryStep],
    layered: Layers | Verdict,
    standards: Path,
) -> Check:
    libraries = libraries_of(layered)
    match library_verdicts(layered).get(check):
        case None:
            action = Whole(
                run=partial(row.judge, libraries=libraries, selected=libraries)
            )
        case verdict:
            action = verdict
    return Check(
        name=check,
        run=action,
        checkers=checkers_of(row.judge),
        units=row.units,
        shipped=FrozenList.of(
            (standards / path).as_posix() for path in row.shipped
        ),
    )


def core_scan(
    context: Context,
    *,
    files: Iterable[PurePosixPath],
) -> scanning.Scan | Malformed:
    match metadata_of(context):
        case Err(error):
            return error
        case metadata:
            libraries = core_crates.libraries(metadata.value)
            return scanning.Scan(
                config=RULES_CORE_CONFIG,
                files=FrozenOrderedSet.of(
                    core_crates.core_files(libraries, files=files)
                ),
                item_matching=scanning.ItemMatching.UNNAMED,
            )


def rule_scans(context: Context) -> FrozenList[scanning.Scan] | Malformed:
    files = FrozenOrderedSet.of(written_in(context, language="rust"))
    match core_scan(context, files=files):
        case Malformed() as error:
            return error
        case core:
            return FrozenList(
                scanning.Scan(
                    config=RULES_CONFIG,
                    files=files,
                    item_matching=scanning.ItemMatching.NAMED,
                ),
                core,
            )


def keyed_rules(check: Check, *, context: Context) -> Check:
    if check.name == "exceptions":
        return amend(
            check,
            to(
                Check,
                shipped=check.shipped
                + FrozenList.of(
                    (HOME / "rules" / name).as_posix()
                    for name in (
                        "drift.py",
                        "serde.py",
                        "serde_labels.py",
                        "serde_paths.py",
                    )
                ),
            ),
        )
    if check.name != "rules":
        return check
    shared_package = resources.files("checks")
    shared = Path(str(shared_package))
    keyed = amend(
        check,
        to(
            Check,
            shipped=check.shipped
            + FrozenList.of(
                path.as_posix()
                for path in (
                    shared / "base/ast_grep.py",
                    shared / "base/sides.py",
                    shared / "languages/checkout.py",
                    shared / "languages/judging.py",
                    shared / "languages/rule_files.py",
                    shared / "languages/scanning.py",
                    shared / "languages/tools.py",
                    shared / "runtime/payloads.py",
                    HOME / "languages/rust.py",
                    HOME / "rules/catalog.py",
                    HOME / "rules/serde.py",
                    HOME / "rules/serde_paths.py",
                    HOME / "rules/sources.py",
                )
            ),
        ),
    )
    if existing(context, names=(MANIFEST.as_posix(),)) is None:
        return keyed
    return resolved_rules.with_analysis(
        keyed, context=context, scans=rule_scans
    )


def cargo_configs(context: Context) -> Iterator[str]:
    project = context.project.resolve()
    snapshot = context.snapshot
    root = (
        snapshot.value.root.resolve() if isinstance(snapshot, Ok) else project
    )
    directories = (
        folder
        for folder in (project, *project.parents)
        if folder.is_relative_to(root)
    )
    for folder in directories:
        for name in ("config", "config.toml"):
            config: Path = folder / ".cargo" / name
            if config.is_file():
                yield config.as_posix()
                break


def checks(context: Context) -> FrozenList[Check]:
    layered = layers(context)
    configured_cargo = FrozenList.of(cargo_configs(context))
    policy = partial(
        policies.policed,
        standard=STANDARD_POLICY,
    )
    scan = partial(
        scanning.scanned,
        scans=rule_scans,
        policy=scanning.ScanPolicy(allowed=allowed_macro),
    )
    declared = (
        *(
            keyed_rules(check, context=context)
            for check in repository_checks(
                context,
                policy=policy,
                scan=scan,
                rule_config=FrozenList(nearest(MANIFEST.as_posix())),
                shipped=policies.shipped_standards(
                    STANDARD_POLICY.configuration,
                    standards=context.standards,
                ),
            )
        ),
        Check(
            name="format",
            run=rustfmt(context, flags=("--check",)),
            checkers=checkers_of(rustfmt),
            units=FORMAT,
            options=CheckOptions(toolchain=Toolchain.PINNED),
            shipped=standard_unless(
                context,
                names=RUSTFMT_CONFIGS,
                name="rustfmt.toml",
            ),
            fix=rustfmt(context),
            recipe=format_recipe(context),
        ),
        Check(
            name="lint",
            run=linted,
            checkers=checkers_of(linted),
            units=LINT,
            options=CheckOptions(toolchain=Toolchain.PINNED),
            launches=Launches.PINNED,
            shipped=FrozenList.of(lint_standards(context)),
        ),
        *(
            rule_check(
                check,
                row=row,
                layered=layered,
                standards=context.standards,
            )
            for check, row in RULES.items()
        ),
        Check(
            name="test",
            run=partial(nextested, check="test"),
            checkers=checkers_of(nextested),
            units=CRATES,
            tools=FrozenList("NEXTEST"),
            options=CheckOptions(
                jobs=JobAllocation.SHARED, toolchain=Toolchain.PINNED
            ),
        ),
        *(
            (
                Check(
                    name="doctest",
                    run=Whole(run=doctested),
                    checkers=checkers_of(doctested),
                    units=CRATES,
                    options=CheckOptions(
                        jobs=JobAllocation.SHARED, toolchain=Toolchain.PINNED
                    ),
                ),
            )
            if has_library(context)
            else ()
        ),
        Check(
            name="mutation",
            run=mutated,
            checkers=checkers_of(mutated),
            units=CRATES,
            tools=FrozenList("CARGO_MUTANTS"),
            shipped=standard_unless(
                context,
                names=(".cargo/mutants.toml",),
                name="mutants.toml",
            ),
            options=CheckOptions(
                jobs=JobAllocation.SHARED,
                toolchain=Toolchain.PINNED,
            ),
        ),
        Check(
            name="unused-dependencies",
            run=Whole(run=unused_dependencies),
            checkers=checkers_of(unused_dependencies),
            tools=FrozenList("CARGO_MACHETE"),
        ),
        Check(
            name=UNUSED_PUBLIC,
            run=Whole(run=unused_public_items),
            checkers=checkers_of(unused_public_items),
            options=CheckOptions(toolchain=Toolchain.PINNED),
        ),
        metrics.duplication(context, formats="rust"),
        metrics.volume("rs"),
    )
    cargo_checks = FrozenOrderedSet(
        "format",
        "lint",
        "rules",
        *RULES,
        "test",
        "doctest",
        "mutation",
        "unused-dependencies",
        UNUSED_PUBLIC,
    )
    add_configs = partial(
        cargo_check, names=cargo_checks, configured=configured_cargo
    )
    return FrozenList.of(map(add_configs, declared))


def cargo_check(
    check: Check,
    *,
    names: OrderedSet[str],
    configured: OrderedSequence[str],
) -> Check:
    return (
        amend(check, to(Check, shipped=FrozenList(*check.shipped, *configured)))
        if check.name in names
        else check
    )


def workspace_packages(context: Context) -> Iterator[str]:
    match metadata_of(context):
        case Err():
            return iter(())
        case metadata:
            return (package.name for package in workspace(metadata.value))


GUIDED: Final = FrozenOrderedDict.of({
    **api.GUIDANCE,
    **core_crates.GUIDANCE,
    **syntax.GUIDANCE,
    **serde.GUIDANCE,
    **serde_labels.GUIDANCE,
    **resolved.GUIDANCE,
    **determinism.GUIDANCE,
    **unused_public.GUIDANCE,
    **evidence.GUIDANCE,
})


def taught(_standards: str) -> Teaching:
    found = profiles.teaching(
        HOME.as_posix(),
        configs=(RULES_CONFIG.as_posix(),),
        core_configs=(RULES_CORE_CONFIG.as_posix(),),
        fragment=CARGO_FRAGMENT,
        clippy=CLIPPY_STANDARD,
    )
    return amend(found, to(Teaching, guided=GUIDED))


@std.effect.do
def exploration(
    context: Context,
    /,
    *,
    targets: OrderedSequence[str],
) -> std.effect.Steps[Command | None, Never]:
    if not (context.project / MANIFEST).is_file():
        return None
    profile = PROPTEST_EXPLORE | FrozenOrderedDict.of({
        PROPTEST_SEED: str(randbits(64))
    })
    return Command(
        argv=FrozenList(
            *cargo_of(context),
            "test",
            "--workspace",
            "--locked",
            "--",
            *targets,
        ),
        env=(yield from environment(context, extra=profile)),
        cwd=context.project.as_posix(),
    )


LANGUAGE: Final = Package(
    language="rust",
    files=RUST_CODE,
    tools=tools,
    checks=defer(checks),
    toolchain=toolchain,
    packages=workspace_packages,
    command_check_scope=NamedPackages(),
    teaching=taught,
    explore=exploration,
)
