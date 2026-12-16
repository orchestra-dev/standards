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
    read,
    ruled,
    texts,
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
from checks.runtime.process import appended, captured, invoked
from checks.runtime.runner import log_of
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    ReadableMapping,
    ReadableSequence,
)
from std.result import Err, Ok, Result, catching, collected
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


MANIFEST: Final = "Cargo.toml"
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


def rust_tools(project: str) -> FrozenList[Tool]:
    owned = any(Path(project, name).exists() for name in TOOLCHAINS)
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
    return Ok(rust_tools(project))


def existing(context: Context, *, names: Iterable[str]) -> str | None:
    return next(
        (name for name in names if Path(context.project, name).exists()),
        None,
    )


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
    extra: ReadableMapping[str, str] = NO_EXTRA,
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
            Path(context.standards, CONFIG, "rustfmt.toml").as_posix(),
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
    return FrozenList((Path(context.standards, CONFIG, name).as_posix(),))


def lint_standards(context: Context) -> Iterator[str]:
    manifest = decode_manifest(read(context.project, path=MANIFEST) or "")
    own = isinstance(manifest, Ok) and declares_lints(manifest.value)
    fragment = Path(context.standards, CONFIG, "Cargo.fragment.toml")
    config = existing(context, names=CLIPPY_CONFIGS)
    return map(
        Path.as_posix,
        (
            *(() if own else (fragment,)),
            Path(context.standards, CLIPPY_STANDARD),
            *((Path(context.project, config),) if config else ()),
        ),
    )


def lints(context: Context) -> Result[FrozenList[str], Malformed]:
    manifest = decode_manifest(read(context.project, path=MANIFEST) or "")
    if isinstance(manifest, Ok) and declares_lints(manifest.value):
        return Ok(BANS)
    fragment = read(
        Path(context.standards, CONFIG).as_posix(),
        path="Cargo.fragment.toml",
    )
    decoded = decode_manifest(fragment or "")
    if isinstance(decoded, Err):
        return Err(decoded.error)
    return Ok(fragment_lints(decoded.value))


def text_at(path: Path) -> str:
    return read(path.parent.as_posix(), path=path.name) or ""


def rewritten(target: Path, *, data: bytes) -> None:
    if target.is_file() and target.read_bytes() == data:
        return
    handle, work = mkstemp(dir=target.parent, prefix=".", suffix=".toml")
    with fdopen(handle, "wb") as written:
        _ = written.write(data)
    _ = Path(work).replace(target)


def configured(
    context: Context,
    *,
    scope: ClippyScope,
    folder: Path,
) -> Result[None, Malformed]:
    standard = Path(context.standards, CLIPPY_STANDARD)
    own = existing(context, names=CLIPPY_CONFIGS)
    base = Path(context.project, own) if own else standard
    based = decode_clippy(text_at(base))
    if isinstance(based, Err):
        return Err(based.error)
    wanted = decode_clippy(text_at(standard))
    if isinstance(wanted, Err):
        return Err(wanted.error)
    config = rendered(based.value, standard=wanted.value, scope=scope)
    folder.mkdir(parents=True, exist_ok=True)
    rewritten(folder / "clippy.toml", data=config.encode())
    return Ok(None)


def cargo_known(text: str | None) -> Records:
    return staged(partial(cargo_wanted, text or ""))


def junit_report(context: Context, *, check: str) -> XmlElement | None:
    junit = Path(context.logs, f"{check}.junit.xml")
    if not junit.is_file():
        return None
    found = decode_xml(logged_text(str(junit)))
    return found.value if isinstance(found, Ok) else None


def credited(
    context: Context,
    *,
    check: str,
    selected: ReadableSequence[str],
    checked: Verdict | None = None,
    undocumented: Iterable[str] = (),
) -> FrozenList[str]:
    metadata = metadata_of(context)
    if isinstance(metadata, Err):
        return FrozenList()
    built = logged_text(str(Path(context.logs, f"{check}.jsonl")))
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
    records: ReadableSequence[Artifact | CompilerMessage],
    checked: Verdict,
) -> Iterator[tuple[str, Reason]]:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return
    metadata = metadata_of(context)
    packages = workspace(metadata.value) if isinstance(metadata, Ok) else ()
    proven = (
        FrozenOrderedSet(checked.passed)
        if isinstance(checked.status, Failed)
        else built_packages(records, packages=packages, root=context.project)
    )
    diagnosed = FrozenOrderedSet(
        str(finding.path) for finding in checked.findings
    )
    unverified = FrozenOrderedSet(
        package for package in packages if package.name not in proven
    )
    yield from (
        (snapshot.value.prefix + file, CLIPPY_UNRUN)
        for file in written_in(context, language="rust")
        if file not in diagnosed
        if owner(file, packages=packages) in unverified
    )


def linted(context: Context, *, selected: ReadableSequence[str]) -> Verdict:
    folder = Path(context.logs, "lint")
    report = Path(context.logs, "lint.jsonl")
    flags = lints(context)
    if isinstance(flags, Err):
        return undecoded(context, check="lint", error=flags.error)
    unconfigured = configured(context, scope=ClippyScope.LINT, folder=folder)
    if isinstance(unconfigured, Err):
        return undecoded(context, check="lint", error=unconfigured.error)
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
            *flags.value,
        ),
        output=str(report),
        log=log_of(context, name="lint"),
        env=environment(
            context,
            extra=FrozenOrderedDict.of({"CLIPPY_CONF_DIR": folder.as_posix()}),
        ),
    )
    if status == NOT_STARTED:
        return NO_CARGO
    emitted = logged_text(str(report))
    decoded = cargo_records(emitted, records=cargo_known(emitted))
    if isinstance(decoded, Err):
        return undecoded(context, check="lint", error=decoded.error)
    messages = compiler_messages(decoded.value)
    with Path(log_of(context, name="lint")).open("ab") as log:
        _ = log.write(rendered_messages(messages).encode())
    found = clippy_findings(Path(context.project).as_posix(), messages=messages)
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
            lint_unrun(context, records=decoded.value, checked=judged),
        ),
    )


def outcome_of(
    context: Context,
    *,
    check: str,
    checked: Verdict,
    selected: ReadableSequence[str],
    completed: RunCompletion,
) -> Verdict:
    if completed is RunCompletion.COMPLETE and isinstance(
        checked.status, Passed
    ):
        return checked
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
    selected: ReadableSequence[str],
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


def targeted(log: str, *, status: int) -> Verdict | None:
    fix = f"rustup target add {CORE_TARGET}"
    if not status or UNINSTALLED not in logged_text(log):
        return None
    with Path(log).open("ab") as written:
        _ = written.write(f"{fix}\n".encode())
    missing = f"the {CORE_TARGET} target {UNINSTALLED}"
    return Verdict(status=Failed(reason=Reason(text=missing, fix=fix)))


def cored(
    context: Context,
    *,
    libraries: Iterable[str],
    selected: ReadableSequence[str],
) -> Verdict:
    checkout = sha256(Path(context.project).resolve().as_posix().encode())
    folder = cache_root(context.environment) / "clippy" / checkout / "core"
    unconfigured = configured(context, scope=ClippyScope.CORE, folder=folder)
    if isinstance(unconfigured, Err):
        return undecoded(context, check="core", error=unconfigured.error)
    log = log_of(context, name="core")
    messages = Path(context.logs, "core.jsonl")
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
        output=str(messages),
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


def core_outcome(
    context: Context,
    *,
    messages: Path,
    tracked: ReadableSequence[str],
    completed: RunCompletion,
) -> Result[Outcome, Malformed]:
    root = context.project
    metadata = metadata_of(context)
    if isinstance(metadata, Err):
        return Err(metadata.error)
    diagnostics = read(root, path=messages.as_posix())
    ran = core_crates.CoreRun(
        metadata=metadata.value,
        diagnostics=diagnostics,
        completed=completed,
        records=cargo_known(diagnostics),
    )
    libraries = core_crates.libraries(metadata.value)
    sources = texts(
        root,
        paths=core_crates.sources_of(libraries, files=tracked),
    )
    return core_crates.run(
        ran,
        found=libraries,
        files=tracked,
        sources=sources,
        exceptions=exceptions_at(root),
    )


def api_of(
    context: Context,
    *,
    built: ReadableSequence[str],
    completed: RunCompletion,
) -> Result[Outcome, Malformed]:
    root = context.project
    metadata = metadata_of(context)
    if isinstance(metadata, Err):
        return Err(metadata.error)
    documents = api.documents(metadata.value, packages=built)
    found = texts(root, paths=documents)
    sources = FrozenList(found.get(document) for document in documents)
    return api.run(
        sources,
        exceptions=exceptions_at(root),
        records=staged(partial(api.wanted, sources)),
        completed=completed,
    )


def documented(
    context: Context,
    *,
    environ: ReadableMapping[str, str],
    library: str,
    check: str = "api",
) -> int:
    log = log_of(context, name=check)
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
        with Path(log).open("ab") as written:
            _ = written.write(
                f"error: could not document `{library}`\n".encode(),
            )
    return status


def apis(
    context: Context,
    *,
    libraries: ReadableSequence[str],
    selected: ReadableSequence[str],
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
    if not undocumented and isinstance(checked.status, Passed):
        return checked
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
    config = Path(context.logs, "nextest.toml")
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
    junit = Path(context.logs, f"{check}.junit.xml")
    reports = FrozenList(
        (glob, Path(context.logs, f"flaky-{index}.json"))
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
            output=str(report),
            log=log_of(context, name=check),
            env=environment(context),
        ):
            return Verdict(status=Failed())
    return ruled(
        context,
        check=check,
        judge=partial(flaked, context, junit=junit, reports=reports),
    )


def flaked(
    context: Context,
    *,
    junit: Path,
    reports: Iterable[tuple[str, Path]],
) -> Result[Outcome, Malformed]:
    root = context.project
    listings = FrozenOrderedDict(
        (glob, decode_nextest_list(read(root, path=report.as_posix()) or ""))
        for glob, report in reports
    )
    report = decode_xml(read(root, path=junit.as_posix()) or "")
    if isinstance(report, Err):
        return Err(report.error)
    return flaky_run(
        report.value,
        listings=listings,
        exceptions=exceptions_at(root),
    )


def junit_run(
    context: Context,
    *,
    check: str,
    junit: Path,
) -> NextestRun | Verdict:
    if not junit.is_file():
        return NextestRun()
    report = decode_xml(logged_text(str(junit)))
    if isinstance(report, Err):
        return undecoded(context, check=check, error=report.error)
    return nextest_run(report.value)


def nextested(
    context: Context,
    *,
    check: str,
    selected: ReadableSequence[str],
) -> Verdict:
    absent = installed(context, TESTER)
    if absent is not None:
        return absent
    junit = Path(context.logs, f"{check}.junit.xml")
    junit.unlink(missing_ok=True)
    excepted = exceptions_at(context.project)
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
    if isinstance(run, Verdict):
        return run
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
        for child in children_of(Path(context.project))
        if child.name != "target"
    )


def mutation_options(context: Context) -> FrozenList[str]:
    if Path(context.project, ".cargo", "mutants.toml").exists():
        return FrozenList()
    return cargo_commands.mutation_options(
        Path(context.standards, CONFIG, "mutants.toml").as_posix(),
        manifest=read(context.project, path=MANIFEST),
    )


def mutation_outcome(
    context: Context,
    *,
    report: Path,
) -> Result[Outcome, Malformed]:
    root = context.project
    outcomes = read(root, path=(report / "outcomes.json").as_posix())
    return mutation_run(
        MutantsRun(
            mutants=decode_mutants(
                read(root, path=(report / "mutants.json").as_posix()) or "",
            ),
            outcomes=decode_mutation_report(outcomes)
            if outcomes is not None
            else None,
        ),
    )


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
        judge=partial(mutation_outcome, context, report=report),
    )


def mutated(context: Context, *, selected: ReadableSequence[str]) -> Verdict:
    absent = installed(context, MUTANTS, TESTER)
    if absent is not None:
        return absent
    return mutants_run(
        context,
        options=mutants_flags(mutation_options(context), selected=selected),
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


def indexed(context: Context, *, libraries: ReadableSequence[str]) -> int:
    if not libraries:
        return 0
    settings = Path(context.logs, "rust-analyzer.json")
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
            Path(context.logs, INDEX).as_posix(),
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
    return scip.index(Path(context.logs, INDEX).read_bytes())


def public_of(
    context: Context,
    *,
    metadata: CargoMetadata,
    built: Iterable[str],
    completed: RunCompletion,
) -> Result[Outcome, Malformed]:
    root = context.project
    documents = FrozenOrderedDict(
        (name, next(iter(api.documents(metadata, packages=(name,))), None))
        for name in built
    )
    found = texts(
        root,
        paths=(document for document in documents.values() if document),
    )
    sources = FrozenOrderedDict(
        (name, found.get(document) if document else None)
        for name, document in documents.items()
    )
    records = staged(partial(public_wanted, FrozenList(sources.values())))
    index = scip_index(context)
    if isinstance(index, Err):
        return Err(index.error)
    publics = FrozenOrderedDict(
        (name, read_public(source, records=records))
        for name, source in sources.items()
    )
    libraries = collected(
        Err(public.error)
        if isinstance(public, Err)
        else Ok((name, public.value))
        for name, public in publics.items()
    )
    if isinstance(libraries, Err):
        return Err(libraries.error)
    roots = package_roots(metadata)
    placed = rooted_libraries(libraries.value, roots=roots)
    if isinstance(placed, Err):
        return Err(placed.error)
    return Ok(
        unused_public.run(
            unused_public.workspace(
                index.value,
                roots=roots,
                texts=texts(
                    root,
                    paths=(
                        document.path.as_posix() for document in index.value
                    ),
                ),
            ),
            libraries=placed.value,
            exceptions=exceptions_at(root),
            completed=completed,
        ),
    )


def unused_public_items(context: Context) -> Verdict:
    absent = installed(context)
    if absent is not None:
        return absent
    metadata = metadata_of(context)
    if isinstance(metadata, Err):
        return undecoded(context, check=UNUSED_PUBLIC, error=metadata.error)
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
        libraries: ReadableSequence[str],
        selected: ReadableSequence[str],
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
    standards: str,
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
            Path(standards, path).as_posix() for path in row.shipped
        ),
    )


def core_scan(
    context: Context, *, files: ReadableSequence[str]
) -> Scan | Verdict:
    metadata = metadata_of(context)
    if isinstance(metadata, Err):
        return undecoded(context, check="rules", error=metadata.error)
    libraries = core_crates.libraries(metadata.value)
    return Scan(
        config=Path(context.standards, RULES_CORE_CONFIG).as_posix(),
        files=FrozenList(
            map(PurePosixPath, core_crates.core_files(libraries, files=files))
        ),
        item_matching=ItemMatching.UNNAMED,
    )


def rule_scans(context: Context) -> FrozenList[Scan] | Verdict:
    files = FrozenList(written_in(context, language="rust"))
    core = core_scan(context, files=files)
    if isinstance(core, Verdict):
        return core
    return FrozenList((
        Scan(
            config=Path(context.standards, RULES_CONFIG).as_posix(),
            files=FrozenList(map(PurePosixPath, files)),
            item_matching=ItemMatching.NAMED,
        ),
        core,
    ))


def keyed_rules(check: Check, *, standards: str) -> Check:
    if check.name != "rules":
        return check
    return replace(
        check,
        shipped=check.shipped
        + FrozenList(
            Path(standards, path).as_posix()
            for path in (
                "checks/src/checks/base/ast_grep.py",
                "checks/src/checks/base/sides.py",
                "checks/src/checks/languages/shared.py",
                "checks/src/checks/runtime/payloads.py",
                "packages/rust/config/rules/utils/in-test.yml",
                "packages/rust/src/standards_rust/languages/rust.py",
                "packages/rust/src/standards_rust/rules/catalog.py",
            )
        ),
    )


def cargo_configs(context: Context) -> Iterator[str]:
    project = Path(context.project).resolve()
    snapshot = context.snapshot
    root = (
        Path(snapshot.value.root).resolve()
        if isinstance(snapshot, Ok)
        else project
    )
    directories = (project, *project.parents)
    return (
        Path(folder, ".cargo", name).as_posix()
        for folder in directories
        if folder.is_relative_to(root)
        if (
            name := next(
                (
                    name
                    for name in ("config", "config.toml")
                    if Path(folder, ".cargo", name).is_file()
                ),
                None,
            )
        )
        is not None
    )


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
                rule_config=manifest(MANIFEST),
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
    configured: ReadableSequence[str],
) -> Check:
    return (
        replace(check, shipped=FrozenList((*check.shipped, *configured)))
        if check.name in names
        else check
    )


def workspace_packages(context: Context) -> Iterator[str]:
    metadata = metadata_of(context)
    if isinstance(metadata, Err):
        return iter(())
    return (package.name for package in workspace(metadata.value))


GUIDED: Final = FrozenOrderedDict.of({
    **api.GUIDANCE,
    **core_crates.GUIDANCE,
    **syntax.GUIDANCE,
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
