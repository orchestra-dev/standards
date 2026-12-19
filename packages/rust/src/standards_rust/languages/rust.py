from dataclasses import replace
from functools import partial
from os import fdopen
from pathlib import Path, PurePosixPath
from tempfile import mkdtemp, mkstemp
from typing import Final, Protocol
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import FLAKY
from checks.base.git_index import listed
from checks.base.pins import PinName
from checks.base.schema import Records
from checks.base.values import Failed, Outcome, Passed, Reason, Skipped, Verdict
from checks.languages.judging import (
    checkers_of,
    exceptions_at,
    readable,
    readable_texts,
    ruled,
    undecoded,
)
from checks.languages.shared import (
    SCC,
    ItemMatching,
    Scan,
    Standard,
    duplication,
    logged_text,
    manifest,
    policed,
    repository_checks,
    scanned,
    sha256,
    shipped_standards,
    volume,
    written_in,
)
from checks.plan.command_checks import NamedPackages
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Command,
    JobAllocation,
    ProgramLookup,
    Rule,
    Timing,
    Toolchain,
    Whole,
)
from checks.plan.tools import Tool
from checks.plan.verdicts import FAILED, NOT_STARTED, exited
from checks.runtime import schemas
from checks.runtime.cache import cache_root
from checks.runtime.markup import decode_xml
from checks.runtime.package import Package, Readers, Teaching
from checks.runtime.process import appended, captured, invoked, kept
from checks.runtime.runner import log_of
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.result import Err, Ok, Result, Steps, catching, collected, do
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.markup import XmlElement
lazy from checks.base.schema import Wanted
lazy from checks.plan.declaration import Context
lazy from std.collections import OrderedMapping, OrderedSet

import standards_rust.rules.cargo
from standards_rust.languages import profiles
from standards_rust.languages.manifests import described
from standards_rust.languages.payloads import (
    DECODERS,
    decode_clippy,
    decode_manifest,
    decode_mutants,
    decode_mutation_report,
    decode_nextest_list,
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
    evidence,
    layering,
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
    passed,
    unfinished,
)
from standards_rust.rules.cargo import (
    cargo_records,
    cargo_wanted,
    owner,
    package_roots,
    unpublished_libraries,
    workspace,
)
from standards_rust.rules.cargo_commands import (
    MUTATED,
    NEXTEST,
    PROPTEST_GATE,
    PROPTEST_MUTATION,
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
    CargoManifest,
    declares_lints,
    fragment_lints,
    nextest_config,
)
from standards_rust.rules.drift import (
    CARGO_FRAGMENT,
    CLIPPY_STANDARD,
    CONFIG,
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

STANDARD_POLICY: Final = Standard(
    configuration=RUST,
    drift=rust_drift,
    wanted=rust_wanted,
    readers=Readers(
        parse=parse,
        findings=rust_sources,
        suppressions=suppressions,
    ),
)

NO_EXTRA: Final = FrozenOrderedDict[str, str]()


def known(wanted: Iterable[Wanted]) -> Records:
    return schemas.known(DECODERS, wanted=wanted)


def staged(want: schemas.Want) -> Records:
    return schemas.staged(DECODERS, want=want)


MANIFEST: Final = PurePosixPath("Cargo.toml")
CORE_TARGET: Final = "wasm32v1-none"
UNINSTALLED: Final = "may not be installed"
TOOLCHAINS: Final = FrozenList(("rust-toolchain", "rust-toolchain.toml"))
RUST_PIN: Final = "RUST"
COMPONENTS: Final = "clippy,rustfmt,rust-analyzer"
RUST_TOOLCHAIN: Final = Tool(
    pin=RUST_PIN,
    version=FrozenList((
        "rustup",
        "which",
        "--toolchain",
        "{}",
        "rust-analyzer",
    )),
    install=f"rustup toolchain install {{}} --component {COMPONENTS} --target {CORE_TARGET}",
)
INDEX: Final = "index.scip"
INDEX_SETTINGS: Final = '{"cfg": {"setTest": false}}\n'
MUTANTS: Final = "cargo-mutants"
MACHETE: Final = "cargo-machete"
TESTER: Final = f"cargo-{NEXTEST}"
PASSED: Final = Verdict(status=Passed())
RULES_CONFIG: Final = f"{CONFIG}/rules/sgconfig.yml"
RULES_CORE_CONFIG: Final = f"{CONFIG}/rules-core/sgconfig.yml"


def cargo(pin: PinName, *, command: str) -> Tool:
    return Tool(
        pin=pin,
        version=FrozenList(("cargo", command, "--version")),
        install=f"cargo install --locked cargo-{command}@{{}}",
    )


def rust_tools(project: Path) -> FrozenList[Tool]:
    owned = any((project / name).exists() for name in TOOLCHAINS)
    return FrozenList((
        *(() if owned else (RUST_TOOLCHAIN,)),
        cargo("NEXTEST", command="nextest"),
        Tool(
            pin="SCCACHE",
            version=FrozenList(("sccache", "--version")),
            install="cargo install --locked sccache@{}",
        ),
        cargo("CARGO_MUTANTS", command="mutants"),
        cargo("CARGO_MACHETE", command="machete"),
        SCC,
    ))


def tools(
    _standards: str,
    *,
    project: str,
) -> Result[FrozenList[Tool], Malformed]:
    return Ok(rust_tools(Path(project)))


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
        return FrozenList(("cargo",))
    return FrozenList(("cargo", f"+{context.pins.RUST}"))


def toolchain(context: Context) -> str:
    if existing(context, names=TOOLCHAINS):
        return ""
    return f"{RUST_PIN}={context.pins.RUST}"


def environment(
    context: Context,
    *,
    extra: OrderedMapping[str, str] = NO_EXTRA,
) -> FrozenOrderedDict[str, str]:
    current = context.environment
    if (
        not wraps_sccache(current)
        or context.tools.locate(
            ProgramLookup(program="sccache", environment=current),
        )
        is None
    ):
        return FrozenOrderedDict(extra.items())
    _ = invoked(context, argv=("sccache", "--start-server"))
    return FrozenOrderedDict.of({"RUSTC_WRAPPER": "sccache", **extra})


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
            (context.standards / CONFIG / "rustfmt.toml").as_posix(),
        )
    )
    return Command(
        argv=FrozenList((*cargo_of(context), "fmt", *flags, *options)),
    )


def standard_unless(
    context: Context,
    *,
    names: Iterable[str],
    name: str,
) -> FrozenList[str]:
    if existing(context, names=names):
        return FrozenList()
    return FrozenList(((context.standards / CONFIG / name).as_posix(),))


def lint_standards(context: Context) -> Iterator[str]:
    manifest = readable(context.project, path=MANIFEST) >> manifest_text
    own = isinstance(manifest, Ok) and declares_lints(manifest.value)
    fragment = context.standards / CONFIG / "Cargo.fragment.toml"
    config = existing(context, names=CLIPPY_CONFIGS)
    return map(
        Path.as_posix,
        (
            *(() if own else (fragment,)),
            context.standards / CLIPPY_STANDARD,
            *((context.project / config,) if config else ()),
        ),
    )


def manifest_text(text: str | None) -> Result[CargoManifest, Malformed]:
    return decode_manifest(text or "")


@do
def lints(context: Context) -> Steps[FrozenList[str], Malformed]:
    source = yield from readable(context.project, path=MANIFEST)
    match manifest_text(source):
        case Ok(found) if declares_lints(found):
            return BANS
        case _:
            fragment = yield from readable(
                context.standards / CONFIG,
                path=PurePosixPath("Cargo.fragment.toml"),
            )
            manifest = yield from manifest_text(fragment)
            return fragment_lints(manifest)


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
    folder: Path,
) -> Steps[None, Malformed]:
    standard = context.standards / CLIPPY_STANDARD
    own = existing(context, names=CLIPPY_CONFIGS)
    base = context.project / own if own else standard
    base_text = yield from text_at(base)
    based = yield from decode_clippy(base_text or "")
    standard_text = yield from text_at(standard)
    wanted = yield from decode_clippy(standard_text or "")
    config = rendered(based, standard=wanted, scope=scope)
    folder.mkdir(parents=True, exist_ok=True)
    rewritten(folder / "clippy.toml", data=config.encode())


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
) -> FrozenList[str]:
    metadata = metadata_of(context)
    match metadata:
        case Err():
            return FrozenList()
        case _:
            pass
    built = logged_text(context.logs / f"{check}.jsonl")
    evidence = Evidence(
        built=built,
        records=cargo_known(built),
        findings=analysis_findings(checked),
        tests=junit_report(context, check=check),
        undocumented=FrozenList(undocumented),
    )
    found = passed(
        check,
        status="1",
        evidence=evidence,
        selected=selected,
        metadata=metadata.value,
    )
    return found.value if isinstance(found, Ok) else FrozenList()


CLIPPY_UNRUN: Final = Reason(text="Clippy could not verify this crate")


def lint_unrun(
    context: Context,
    *,
    records: OrderedSequence[Artifact | CompilerMessage],
    checked: Verdict,
) -> Iterator[tuple[str, Reason]]:
    snapshot = context.snapshot
    match snapshot:
        case Err():
            return
        case _:
            pass
    metadata = metadata_of(context)
    packages = workspace(metadata.value) if isinstance(metadata, Ok) else ()
    proven = (
        FrozenOrderedSet(checked.passed)
        if isinstance(checked.status, Failed)
        else built_packages(
            records, packages=packages, root=PurePosixPath(context.project)
        )
    )
    diagnosed = FrozenOrderedSet(finding.path for finding in checked.findings)
    unverified = FrozenOrderedSet(
        package for package in packages if package.name not in proven
    )
    yield from (
        (snapshot.value.prefix + file.as_posix(), CLIPPY_UNRUN)
        for file in written_in(context, language="rust")
        if file not in diagnosed
        if owner(file, packages=packages) in unverified
    )


def linted(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    match lint_outcome(context, selected=selected):
        case Err(error):
            return undecoded(context, check="lint", error=error)
        case checked:
            return checked.value


@do
def lint_outcome(
    context: Context, *, selected: OrderedSequence[str]
) -> Steps[Verdict, Malformed]:
    folder = context.logs / "lint"
    report = context.logs / "lint.jsonl"
    log = log_of(context, name="lint")
    flags = yield from lints(context)
    _ = yield from configured(context, scope=ClippyScope.LINT, folder=folder)
    status = captured(
        context,
        argv=(
            *cargo_of(context),
            "clippy",
            "--workspace",
            "--keep-going",
            "--all-targets",
            "--message-format=json",
            "--",
            *flags,
        ),
        output=report,
        log=log,
        env=environment(
            context,
            extra=FrozenOrderedDict.of({"CLIPPY_CONF_DIR": folder.as_posix()}),
        ),
    )
    if status == NOT_STARTED:
        return NO_CARGO
    emitted = logged_text(report)
    decoded = yield from cargo_records(emitted, records=cargo_known(emitted))
    messages = compiler_messages(decoded)
    kept(log, text=rendered_messages(messages).encode())
    found = clippy_findings(PurePosixPath(context.project), messages=messages)
    judged = outcome_of(
        context,
        check="lint",
        checked=Verdict(status=Passed(), findings=found),
        selected=selected,
        completed=RunCompletion.COMPLETE
        if status == 0
        else RunCompletion.INCOMPLETE,
    )
    return replace(
        judged,
        unrun=FrozenOrderedDict(
            lint_unrun(context, records=decoded, checked=judged),
        ),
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


def cored(
    context: Context,
    *,
    libraries: Iterable[str],
    selected: OrderedSequence[str],
) -> Verdict:
    project: Path = context.project
    checkout = sha256(project.resolve().as_posix().encode())
    folder = cache_root(context.environment) / "clippy" / checkout / "core"
    match configured(context, scope=ClippyScope.CORE, folder=folder):
        case Err(error):
            return undecoded(context, check="core", error=error)
        case _:
            pass
    log = log_of(context, name="core")
    messages = context.logs / "core.jsonl"
    status = captured(
        context,
        argv=(
            *cargo_of(context),
            "clippy",
            "--keep-going",
            "--lib",
            "--target",
            CORE_TARGET,
            "--all-features",
            "--message-format=json",
            *(word for library in libraries for word in ("-p", library)),
            "--",
            "--cap-lints",
            "warn",
        ),
        output=messages,
        log=log,
        env=environment(
            context,
            extra=FrozenOrderedDict.of({"CLIPPY_CONF_DIR": folder.as_posix()}),
        ),
    )
    if status == NOT_STARTED:
        return NO_CARGO
    untargeted = targeted(log, status=status)
    if untargeted is not None:
        return untargeted
    tracked = listed(context.snapshot, globs=("*",))
    checked = ruled(
        context,
        check="core",
        judge=partial(
            core_outcome,
            context,
            messages=messages,
            tracked=tracked,
            completed=RunCompletion.COMPLETE
            if not status
            else RunCompletion.INCOMPLETE,
        ),
    )
    return outcome_of(
        context,
        check="core",
        checked=checked,
        selected=selected,
        completed=RunCompletion.COMPLETE
        if not status
        else RunCompletion.INCOMPLETE,
    )


@do
def core_outcome(
    context: Context,
    *,
    messages: Path,
    tracked: OrderedSequence[PurePosixPath],
    completed: RunCompletion,
) -> Steps[Outcome, Malformed]:
    root = context.project
    metadata = yield from metadata_of(context)
    diagnostics = yield from readable(root, path=messages)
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
    sources = FrozenList(found.get(document) for document in documents)
    exceptions = yield from exceptions_at(root)
    outcome = yield from api.run(
        sources,
        exceptions=exceptions,
        records=staged(partial(api.wanted, sources)),
        completed=completed,
    )
    return outcome


def documented(
    context: Context,
    *,
    environ: OrderedMapping[str, str],
    library: str,
    check: str = "api",
) -> int:
    log: Path = log_of(context, name=check)
    status = appended(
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
        with log.open("ab") as written:
            _ = written.write(
                f"error: could not document `{library}`\n".encode(),
            )
    return status


def apis(
    context: Context,
    *,
    libraries: OrderedSequence[str],
    selected: OrderedSequence[str],
) -> Verdict:
    environ = environment(context)
    statuses = FrozenOrderedDict(
        (library, documented(context, environ=environ, library=library))
        for library in libraries
    )
    if NOT_STARTED in statuses.values():
        return NO_CARGO
    built = FrozenList(name for name, status in statuses.items() if not status)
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
    checked = ruled(
        context,
        check="api",
        judge=partial(api_of, context, built=built, completed=completed),
    )
    undocumented = FrozenList(unfinished(statuses))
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


def listed_flaky(
    context: Context,
    *,
    check: str,
    config: Path,
    globs: Iterable[str],
) -> Verdict:
    junit = context.logs / f"{check}.junit.xml"
    reports = FrozenList(
        (glob, context.logs / f"flaky-{index}.json")
        for index, glob in enumerate(globs)
    )
    for glob, report in reports:
        if captured(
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
            env=environment(context),
        ):
            return Verdict(status=Failed())
    return ruled(
        context,
        check=check,
        judge=partial(flaked, context, junit=junit, reports=reports),
    )


@do
def flaked(
    context: Context,
    *,
    junit: Path,
    reports: Iterable[tuple[str, Path]],
) -> Steps[Outcome, Malformed]:
    root = context.project
    paths = FrozenList(reports)
    sources = yield from readable_texts(
        root,
        paths=(path for _, path in paths),
    )
    listings = FrozenOrderedDict(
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


def junit_run(
    context: Context,
    *,
    check: str,
    junit: Path,
) -> NextestRun | Verdict:
    match readable(context.project, path=junit) >> nextest_document:
        case Err(error):
            return undecoded(context, check=check, error=error)
        case report:
            return report.value


def nextest_document(source: str | None) -> Result[NextestRun, Malformed]:
    if source is None:
        return Ok(NextestRun())
    return decode_xml(source) >> nextest_run


def nextested(
    context: Context,
    *,
    check: str,
    selected: OrderedSequence[str],
) -> Verdict:
    absent = installed(context, TESTER)
    if absent is not None:
        return absent
    junit: Path = context.logs / f"{check}.junit.xml"
    junit.unlink(missing_ok=True)
    match exceptions_at(context.project):
        case Err(error):
            return undecoded(context, check=check, error=error)
        case loaded:
            excepted = loaded.value
    globs = FrozenList(FrozenOrderedSet(map(str, excepted.paths(FLAKY))))
    config = nextest_settings(context, junit=junit, exceptions=excepted)
    status = appended(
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
        env=environment(context, extra=PROPTEST_GATE),
    )
    if status == NOT_STARTED:
        return NO_CARGO
    run = junit_run(context, check=check, junit=junit)
    match run:
        case Verdict():
            return run
        case _:
            pass
    if status:
        return Verdict(
            status=Failed(),
            findings=run.findings,
            passed=credited(context, check=check, selected=selected),
        )
    stale = (
        listed_flaky(context, check=check, config=config, globs=globs)
        if globs
        else PASSED
    )
    return nextest_verdict(run.findings, stale=stale, stability=run.stability)


def doctested(context: Context) -> Verdict:
    status = appended(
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
        env=environment(context, extra=PROPTEST_GATE),
    )
    return exited(status, missing=NO_CARGO)


@catching(OSError)
def listed_children(folder: Path) -> FrozenList[Path]:
    return FrozenList(folder.iterdir())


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
        (context.standards / CONFIG / "mutants.toml").as_posix(),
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


def mutants_run(
    context: Context,
    *,
    options: Iterable[str],
) -> Verdict:
    log = log_of(context, name="mutation")
    output = Path(mkdtemp(prefix="mutation.", dir=context.logs))
    environ = environment(context, extra=PROPTEST_MUTATION)
    status = appended(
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
    return ruled(
        context,
        check="mutation",
        judge=partial(mutation_outcome, report=report),
    )


def mutated(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    absent = installed(context, MUTANTS, TESTER)
    if absent is not None:
        return absent
    match mutation_options(context):
        case Err(error):
            return undecoded(context, check="mutation", error=error)
        case configured:
            return mutants_run(
                context,
                options=mutants_flags(configured.value, selected=selected),
            )


def unused_dependencies(context: Context) -> Verdict:
    absent = installed(context, MACHETE)
    if absent is not None:
        return absent
    log = log_of(context, name="unused-dependencies")
    status = appended(context, argv=(*cargo_of(context), "machete"), log=log)
    if status == NOT_STARTED:
        return unstarted(logged_text(log))
    return Verdict(status=Passed() if status == 0 else Failed())


def analyzer_of(context: Context) -> Iterator[str]:
    return (
        word.replace("cargo", "rust-analyzer") for word in cargo_of(context)
    )


def indexed(context: Context, *, libraries: OrderedSequence[str]) -> int:
    if not libraries:
        return 0
    settings: Path = context.logs / "rust-analyzer.json"
    _ = settings.write_text(INDEX_SETTINGS, encoding="utf-8")
    return appended(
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
        env=environment(context),
    )


def public_documents(
    context: Context,
    *,
    libraries: Iterable[str],
) -> OrderedMapping[str, int]:
    environ = environment(context)
    return FrozenOrderedDict(
        (
            library,
            documented(
                context,
                environ=environ,
                library=library,
                check=UNUSED_PUBLIC,
            ),
        )
        for library in libraries
    )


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
    documents = FrozenOrderedDict[str, PurePosixPath | None](
        (name, next(iter(api.documents(metadata, packages=(name,))), None))
        for name in built
    )
    found = yield from readable_texts(
        root,
        paths=(document for document in documents.values() if document),
    )
    sources = FrozenOrderedDict[str, str | None](
        (name, found.get(document) if document else None)
        for name, document in documents.items()
    )
    records = staged(partial(public_wanted, FrozenList(sources.values())))
    index = yield from scip_index(context)
    publics = FrozenOrderedDict(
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


def unused_public_items(context: Context) -> Verdict:
    absent = installed(context)
    if absent is not None:
        return absent
    metadata = metadata_of(context)
    match metadata:
        case Err(error):
            return undecoded(context, check=UNUSED_PUBLIC, error=error)
        case _:
            pass
    libraries = unpublished_libraries(metadata.value)
    statuses = public_documents(context, libraries=libraries)
    log = log_of(context, name=UNUSED_PUBLIC)
    stopped = unused_public.stopped(
        statuses,
        indexed=indexed(context, libraries=libraries),
        log=logged_text(log),
    )
    if stopped is not None:
        return stopped
    built = FrozenList(name for name, code in statuses.items() if not code)
    checked = ruled(
        context,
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
    return unused_public.settled(checked, statuses=statuses)


class LibraryStep(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        libraries: OrderedSequence[str],
        selected: OrderedSequence[str],
    ) -> Verdict: ...


RULES: Final[FrozenOrderedDict[str, Rule[LibraryStep]]] = FrozenOrderedDict.of({
    "core": Rule(
        judge=cored,
        units=CORE,
        shipped=FrozenList((CLIPPY_STANDARD,)),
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
    return Check(
        name=check,
        run=library_verdicts(layered).get(
            check,
            Whole(
                run=partial(row.judge, libraries=libraries, selected=libraries),
            ),
        ),
        checkers=checkers_of(row.judge),
        units=row.units,
        shipped=FrozenList(
            (standards / path).as_posix() for path in row.shipped
        ),
    )


def core_scan(
    context: Context, *, files: OrderedSequence[PurePosixPath]
) -> Scan | Verdict:
    match metadata_of(context):
        case Err(error):
            return undecoded(context, check="rules", error=error)
        case metadata:
            libraries = core_crates.libraries(metadata.value)
            return Scan(
                config=(context.standards / RULES_CORE_CONFIG).as_posix(),
                files=FrozenList(
                    core_crates.core_files(libraries, files=files)
                ),
                item_matching=ItemMatching.UNNAMED,
            )


def rule_scans(context: Context) -> FrozenList[Scan] | Verdict:
    files = FrozenList(written_in(context, language="rust"))
    match core_scan(context, files=files):
        case Verdict() as verdict:
            return verdict
        case core:
            return FrozenList((
                Scan(
                    config=(context.standards / RULES_CONFIG).as_posix(),
                    files=FrozenList(map(PurePosixPath, files)),
                    item_matching=ItemMatching.NAMED,
                ),
                core,
            ))


def keyed_rules(check: Check, *, standards: Path) -> Check:
    if check.name == "exceptions":
        return replace(
            check,
            shipped=check.shipped
            + FrozenList(
                (
                    standards / "packages/rust/src/standards_rust/rules" / name
                ).as_posix()
                for name in (
                    "drift.py",
                    "serde.py",
                    "serde_labels.py",
                    "serde_paths.py",
                )
            ),
        )
    if check.name != "rules":
        return check
    return replace(
        check,
        shipped=check.shipped
        + FrozenList(
            (standards / path).as_posix()
            for path in (
                "checks/src/checks/base/ast_grep.py",
                "checks/src/checks/base/sides.py",
                "checks/src/checks/languages/shared.py",
                "checks/src/checks/runtime/payloads.py",
                f"{CONFIG}/rules/utils/bool-type.yml",
                f"{CONFIG}/rules/utils/in-test.yml",
                f"{CONFIG}/rules/utils/serde-bool-conversion.yml",
                "packages/rust/src/standards_rust/languages/rust.py",
                "packages/rust/src/standards_rust/rules/catalog.py",
            )
        ),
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
    configured_cargo = FrozenList(cargo_configs(context))
    declared = (
        *(
            keyed_rules(check, standards=context.standards)
            for check in repository_checks(
                context,
                policy=partial(
                    policed,
                    standard=STANDARD_POLICY,
                    decoders=DECODERS,
                ),
                scan=partial(scanned, scans=rule_scans, allowed=allowed_macro),
                rule_config=manifest(MANIFEST.as_posix()),
                shipped=shipped_standards(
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
        ),
        Check(
            name="lint",
            run=linted,
            checkers=checkers_of(linted),
            units=LINT,
            options=CheckOptions(toolchain=Toolchain.PINNED),
            shipped=FrozenList(lint_standards(context)),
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
            tools=FrozenList(("NEXTEST",)),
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
            tools=FrozenList(("CARGO_MUTANTS",)),
            shipped=standard_unless(
                context,
                names=(".cargo/mutants.toml",),
                name="mutants.toml",
            ),
            options=CheckOptions(
                jobs=JobAllocation.SHARED,
                timing=Timing.REPORT,
                toolchain=Toolchain.PINNED,
            ),
        ),
        Check(
            name="unused-dependencies",
            run=Whole(run=unused_dependencies),
            checkers=checkers_of(unused_dependencies),
            tools=FrozenList(("CARGO_MACHETE",)),
        ),
        Check(
            name=UNUSED_PUBLIC,
            run=Whole(run=unused_public_items),
            checkers=checkers_of(unused_public_items),
            options=CheckOptions(toolchain=Toolchain.PINNED),
        ),
        duplication(context, formats="rust"),
        volume("rs"),
    )
    cargo_checks = FrozenOrderedSet((
        "format",
        "lint",
        *RULES,
        "test",
        "doctest",
        "mutation",
        "unused-dependencies",
        UNUSED_PUBLIC,
    ))
    add_configs = partial(
        cargo_check, names=cargo_checks, configured=configured_cargo
    )
    return FrozenList(map(add_configs, declared))


def cargo_check(
    check: Check,
    *,
    names: OrderedSet[str],
    configured: OrderedSequence[str],
) -> Check:
    return (
        replace(check, shipped=FrozenList((*check.shipped, *configured)))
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
    **determinism.GUIDANCE,
    **unused_public.GUIDANCE,
    **evidence.GUIDANCE,
})


def taught(standards: str) -> Teaching:
    found = profiles.teaching(
        standards,
        configs=(RULES_CONFIG,),
        core_configs=(RULES_CORE_CONFIG,),
        fragment=CARGO_FRAGMENT,
        clippy=CLIPPY_STANDARD,
    )
    return replace(found, guided=GUIDED)


LANGUAGE: Final = Package(
    language="rust",
    files=RUST_CODE,
    tools=tools,
    checks=checks,
    toolchain=toolchain,
    packages=workspace_packages,
    command_check_scope=NamedPackages(),
    teaching=taught,
)
