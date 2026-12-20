from dataclasses import asdict, replace
from fnmatch import fnmatchcase
from functools import partial
from hashlib import sha256
from importlib import resources
from json import dumps
from operator import contains
from pathlib import Path, PurePath, PurePosixPath
from sys import executable
from tempfile import TemporaryDirectory
from typing import (
    Final,
    Never,
    NotRequired,
    TypedDict,
    TypeIs,
    assert_never,
    final,
)
lazy from collections.abc import Callable, Generator, Iterable, Iterator

import std.result
from checks.base import package_json
from checks.base.exceptions import UNUSED, RuleId
from checks.base.git_index import listed, project, project_entries
from checks.base.guidance import Guided, Topic
from checks.base.package_json import (
    MANIFEST_PATH,
    PACKAGE_MANIFEST,
    Manifests,
    load_package_json,
)
from checks.base.pins import PinName, Pins
from checks.base.values import (
    Failed,
    Outcome,
    Passed,
    Reason,
    Skipped,
    Verdict,
    normalized,
    reason_of,
)
from checks.languages import metrics, policies, scanning
from checks.languages.checkout import files
from checks.languages.judging import (
    accepted,
    applied,
    checkers_of,
    exceptions_at,
    readable,
    readable_texts,
    ruled,
    told,
    undecoded,
)
from checks.languages.repository import repository_checks
from checks.languages.tools import into, piped
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Command,
    Context,
    JobAllocation,
    PerDefinition,
    ProgramLookup,
    Timing,
    Toolchain,
    Whole,
)
from checks.plan.package import Package
from checks.plan.skills import Formatter, Teaching
from checks.plan.tools import Tool
from checks.plan.units import (
    DEFINITIONS,
    EXCEPTED,
    Config,
    Everywhere,
    Matching,
    PerFile,
    PerMutant,
    PerTest,
    Units,
    at_root,
    config_names,
    nearest,
    setting_path,
)
from checks.plan.verdicts import FAILED, NOT_STARTED, exited
from checks.runtime import schemas
from checks.runtime.adapters import offload
from checks.runtime.cache import cache_root
from checks.runtime.process import appended, captured, invoked, kept
from checks.runtime.runner import defer, log_of
from librarian.core.units import Interface
from std.codec import Json, JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.effect import Effect, Scope, Steps, do, settled
from std.files import temp_directory
from std.record import record, stateful
from std.result import Err, Ok, Result, catching, collected, failing
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.git_index import File, Snapshot
lazy from checks.plan.declaration import Definition
lazy from checks.runtime.schemas import Decoders

from standards_typescript.languages import payloads, vitest_setup
from standards_typescript.rules import (
    format_scopes,
    knip,
    layering,
    mutation,
    node_commands,
    policy,
    reports,
    staleness,
    tool_output,
)
from standards_typescript.rules.catalog import TYPESCRIPT_CODE
from standards_typescript.rules.config import (
    OXLINT_INSPECTION,
    OXLINT_SETTINGS,
    ConfigPurpose,
    OxlintAnalysis,
)
from standards_typescript.rules.drift import (
    CONFIG,
    TSCONFIG,
    TYPESCRIPT,
    oxlint_validate,
    typescript_drift,
    typescript_wanted,
)
from standards_typescript.rules.format_scopes import (
    Formatting,
    workspace_format,
)
from standards_typescript.rules.knip import KNIP_FIELDS, KnipHint, KnipMode
from standards_typescript.rules.layering import Mapped
from standards_typescript.rules.policy import parse
from standards_typescript.rules.reports import (
    Line,
    StrykerFile,
    StrykerLocation,
    StrykerMutant,
    VitestCase,
    VitestFile,
)
from standards_typescript.rules.staleness import (
    Audit,
    LintAudit,
    LintReport,
)
from standards_typescript.rules.tool_config import (
    STRYKER_FIELDS,
    OxlintRead,
    OxlintSetup,
    OxlintTemplates,
    StrykerSetup,
    StrykerTemplates,
    oxlint_config,
    oxlint_inspected,
    oxlint_paths,
    render,
    stryker_config,
    stryker_config_of,
)
from standards_typescript.rules.tool_lock import Lock, lock_mismatch
from standards_typescript.rules.tool_output import (
    KnipRow,
    KnipSymbol,
    OxlintDiagnostic,
    Span,
)
from standards_typescript.rules.tsgolint import Launch, merged
from standards_typescript.rules.tsx import tsx_twin


class LinePayload(TypedDict, extra_items=JsonValue):
    line: int


class VitestCasePayload(TypedDict, extra_items=JsonValue):
    fullName: str
    status: str
    failureMessages: NotRequired[FrozenList[str]]
    location: NotRequired[LinePayload | None]


class VitestFilePayload(TypedDict, extra_items=JsonValue):
    name: str
    status: str
    assertionResults: FrozenList[VitestCasePayload]
    message: NotRequired[str]
    startTime: NotRequired[float | None]
    endTime: NotRequired[float | None]


class VitestReport(TypedDict, extra_items=JsonValue):
    testResults: FrozenList[VitestFilePayload]


class StrykerLocationPayload(TypedDict, extra_items=JsonValue):
    start: LinePayload


class StrykerMutantPayload(TypedDict, extra_items=JsonValue):
    mutatorName: str
    status: str
    location: StrykerLocationPayload
    replacement: NotRequired[str]


class StrykerFilePayload(TypedDict, extra_items=JsonValue):
    mutants: FrozenList[StrykerMutantPayload]


class StrykerReport(TypedDict, extra_items=JsonValue):
    files: FrozenOrderedDict[str, StrykerFilePayload]


def line_of(payload: LinePayload) -> Line:
    return Line(line=payload.get("line"))


def vitest_case(payload: VitestCasePayload) -> VitestCase:
    location = payload.get("location")
    return VitestCase(
        full_name=payload.get("fullName"),
        status=payload.get("status"),
        failure_messages=FrozenList(payload.get("failureMessages", ())),
        location=line_of(location) if location is not None else None,
    )


def vitest_file(payload: VitestFilePayload) -> VitestFile:
    return VitestFile(
        name=payload.get("name"),
        status=payload.get("status"),
        assertion_results=FrozenList(
            (vitest_case(case) for case in payload.get("assertionResults")),
        ),
        message=payload.get("message", ""),
        seconds=reports.file_seconds(
            payload.get("startTime"), end_ms=payload.get("endTime")
        ),
    )


def stryker_mutant(payload: StrykerMutantPayload) -> StrykerMutant:
    location = payload.get("location")
    return StrykerMutant(
        mutator_name=payload.get("mutatorName"),
        status=payload.get("status"),
        location=StrykerLocation(start=line_of(location.get("start"))),
        replacement=payload.get("replacement", ""),
    )


def stryker_files(
    report: StrykerReport,
) -> OrderedMapping[str, StrykerFile]:
    return FrozenOrderedDict(
        (
            path,
            StrykerFile(
                mutants=FrozenList(
                    stryker_mutant(mutant) for mutant in file.get("mutants")
                ),
            ),
        )
        for path, file in report.get("files").items()
    )


def vitest_verdict(
    text: str | None,
    *,
    root: PurePath,
    status: int,
) -> Result[Verdict, Malformed]:
    match (Json(VitestReport).parse(text)) if text is not None else None:
        case None:
            return Ok(exited(status, missing=NO_NODE))
        case Ok(report):
            files = FrozenList(
                vitest_file(item) for item in report.get("testResults")
            )
            verdict = exited(
                status,
                missing=NO_NODE,
                findings=reports.vitest(files, root=root),
            )
            durations = FrozenOrderedDict(
                reports.vitest_times(files, root=root)
            )
            return Ok(
                replace(
                    verdict,
                    duration_by_scope=durations,
                )
            )
        case failed:
            return Err(failed.error)


DECODERS: Final[Decoders] = schemas.DECODERS | FrozenOrderedDict((
    schemas.declared(KNIP_FIELDS, decode=payloads.decode_knip),
    schemas.declared(OXLINT_INSPECTION, decode=payloads.decode_inspection),
    schemas.declared(OXLINT_SETTINGS, decode=payloads.decode_oxlint),
    schemas.declared(PACKAGE_MANIFEST, decode=schemas.decode_package),
    schemas.declared(STRYKER_FIELDS, decode=payloads.decode_stryker),
    schemas.declared(TSCONFIG, decode=payloads.decode_tsconfig),
))
PACKAGE: Final = resources.files("standards_typescript")
HOME: Final = Path(str(PACKAGE))

STANDARD_POLICY: Final = policies.Standard(
    configuration=replace(TYPESCRIPT, home=HOME.as_posix()),
    drift=typescript_drift,
    wanted=typescript_wanted,
    parse=parse,
    findings=policy.findings,
    suppressions=policy.suppressions,
    decoders=DECODERS,
)


EFFECT: Final = "npm install effect@{} && npm install -D @effect/vitest@{}"
STRYKER: Final = (
    "npm install -D @stryker-mutator/core@{} @stryker-mutator/vitest-runner@{}"
)
TOOLS: Final = f"{CONFIG}/tools"
MANIFEST: Final = package_json.MANIFEST
LOCK: Final = "package-lock.json"
NODE_MODULES: Final = "node_modules/"
STANDARD: Final = CONFIG
OWN_PARTS: Final = ("fixtures/",)
LOCKS: Final = FrozenOrderedSet((
    "package-lock.json",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
))
REGULAR: Final = FrozenOrderedSet(("100644", "100755"))
COMPILER: Final = "tsconfig.json"
OXLINT: Final = "oxlint.config.ts"
OXFMT_CONFIG: Final = ".oxfmtrc.json"
RULES_FOLDER: Final = f"{CONFIG}/rules"
SGCONFIG: Final = "sgconfig.yml"
NO_NODE: Final = Verdict(
    status=Skipped(
        reason=Reason(text="node not installed", fix="install Node"),
    ),
)
NO_NPM: Final = Verdict(
    status=Skipped(
        reason=Reason(
            text="npm not installed",
            fix="install Node, which brings npm",
        ),
    ),
)
SCRIPTS: Final = FrozenList((
    "*.ts",
    "*.tsx",
    "*.mts",
    "*.cts",
    "*.js",
    "*.mjs",
    "*.cjs",
    "*.jsx",
))
LINT_TOOLS: Final = FrozenList((
    "OXLINT",
    "OXLINT_TSGOLINT",
    "CLOUDFLARE_OXLINT_CONFIG",
    "TYPESCRIPT",
    "EFFECT_TSGO",
))
TSGOLINT: Final = "checks-tsgolint"
TSGOLINT_PATH: Final = "OXLINT_TSGOLINT_PATH"
RESOLVE_TSGOLINT: Final = (
    "require.resolve(`@oxlint-tsgolint/${process.platform}-${process.arch}"
    '/tsgolint${process.platform === "win32" ? ".exe" : ""}`)'
)


STRYKER_CONFIGS: Final = FrozenList(
    PurePosixPath(f"{name}.{extension}")
    for name in (
        "stryker.conf",
        "stryker.config",
        ".stryker.conf",
        ".stryker.config",
    )
    for extension in ("json", "js", "mjs", "cjs")
)
STRYKER_FALLBACK: Final = f"{knip.CACHE}/stryker-fallback.json"
STRYKER_CORE: Final = "node_modules/@stryker-mutator/core"
SHELL: Final = "shell"
KNIP_HINTS: Final = "knip-hints.config.mjs"
HINTS_SUFFIX: Final = ".hints.json"
STRYKER_TOOLS: Final = FrozenList(("STRYKER", "VITEST", "EFFECT"))
NO_STRYKER: Final = Verdict(
    status=Skipped(
        reason=Reason(
            text="@stryker-mutator/core not installed",
            fix="install it with npm install -D @stryker-mutator/core @stryker-mutator/vitest-runner",
        ),
    ),
)
NO_MANIFEST: Final = Verdict(
    status=Skipped(reason=Reason(text="no package.json, so nothing to mutate")),
)
NO_SCRIPTS: Final = Verdict(
    status=Skipped(reason=Reason(text="no script the Stryker config mutates")),
)
VITEST: Final = "node_modules/vitest"
VITEST_CONFIGS: Final = config_names(
    *(
        f"{name}.config.{suffix}"
        for name in ("vitest", "vite")
        for suffix in ("ts", "mts", "cts", "js", "mjs", "cjs")
    ),
)
VITEST_FILES: Final = FrozenList(("vitest.config.ts", "vitest.setup.ts"))
VITEST_CONFIG: Final = f"{knip.CACHE}/vitest.config.ts"
VITEST_PROFILE: Final = f"{knip.CACHE}/vitest.fast-check.config.ts"
VITEST_TOOLS: Final = FrozenList(("VITEST", "EFFECT"))
KNIP_TOOLS: Final = FrozenList(("KNIP",))
NO_VITEST: Final = Verdict(
    status=Skipped(
        reason=Reason(
            text="vitest not installed",
            fix="install it with npm install -D vitest",
        ),
    ),
)


def installed(pin: PinName, *, package: str, install: str) -> Tool:
    script = (HOME / STANDARD / SHELL / "package-version.ts").as_posix()
    return Tool(
        pin=pin,
        version=FrozenList(("node", script, package)),
        install=install,
    )


PROJECT_TOOLS: Final = FrozenOrderedDict.of({
    "vitest": FrozenList((
        installed(
            "VITEST",
            package="vitest",
            install="npm install -D vitest@{} @vitest/coverage-v8@{}",
        ),
    )),
    "@effect/vitest": FrozenList((
        installed(
            "EFFECT",
            package="effect",
            install=EFFECT,
        ),
        installed(
            "EFFECT",
            package="@effect/vitest",
            install=EFFECT,
        ),
    )),
    "@stryker-mutator/core": FrozenList((
        installed(
            "STRYKER",
            package="@stryker-mutator/core",
            install=STRYKER,
        ),
    )),
})


def project_tools(project: Path) -> Result[FrozenList[Tool], Malformed]:
    match text := readable(project, path=MANIFEST_PATH):
        case Err(error):
            return Err(error)
        case _:
            loaded = load_package_json(
                schemas.decode_package(text.value)
                if text.value is not None
                else None,
            )
    match loaded:
        case Err():
            return Ok(FrozenList())
        case _:
            found = loaded.value
    declared = FrozenOrderedSet((*found.dependencies, *found.dev_dependencies))
    return Ok(
        FrozenList(
            tool
            for package, tools in PROJECT_TOOLS.items()
            if package in declared
            for tool in tools
        ),
    )


def tools(
    _standards: str,
    *,
    project: str,
) -> Result[FrozenList[Tool], Malformed]:
    match found := project_tools(Path(project)):
        case Ok(declared):
            return Ok(
                FrozenList((
                    Tool(
                        pin="NODE",
                        version=FrozenList(("node", "--version")),
                        install=(
                            "nvm install {}, or another way to put Node {} on PATH"
                        ),
                    ),
                    *declared,
                    metrics.SCC,
                )),
            )
        case Err(error):
            return Err(error)
        case _:
            assert_never(found)


class LockedPackage(TypedDict, total=False, extra_items=JsonValue):
    version: str
    dependencies: FrozenOrderedDict[str, str]


class ToolsLock(TypedDict, extra_items=JsonValue):
    packages: FrozenOrderedDict[str, LockedPackage]


def lock_of(document: ToolsLock) -> Lock:
    packages = document.get("packages")
    root = packages.get("", LockedPackage())
    return Lock(
        declared=root.get("dependencies", FrozenOrderedDict[str, str]()),
        resolved=FrozenOrderedDict(
            (path.removeprefix(NODE_MODULES), version)
            for path, package in packages.items()
            if path.startswith(NODE_MODULES)
            and (version := package.get("version")) is not None
        ),
    )


class OxlintSpan(TypedDict, extra_items=JsonValue):
    line: int
    column: int


class OxlintLabel(TypedDict, extra_items=JsonValue):
    span: OxlintSpan


class OxlintItem(TypedDict, extra_items=JsonValue):
    message: str
    code: NotRequired[str]
    severity: str
    filename: str
    labels: NotRequired[FrozenList[OxlintLabel]]
    help: NotRequired[str | None]


class OxlintReport(TypedDict, extra_items=JsonValue):
    diagnostics: FrozenList[OxlintItem]


def span_of(label: OxlintLabel) -> Span:
    span = label.get("span")
    return Span(line=span.get("line"), column=span.get("column"))


def oxlint_diagnostics(report: OxlintReport) -> Iterator[OxlintDiagnostic]:
    return (
        OxlintDiagnostic(
            message=item.get("message"),
            code=item.get("code") or "oxlint",
            severity=item.get("severity"),
            filename=item.get("filename"),
            span=next(
                (span_of(label) for label in item.get("labels", ())), None
            ),
        )
        for item in report.get("diagnostics")
    )


@std.result.do
def decoded_oxlint(
    text: str,
) -> std.result.Steps[FrozenList[OxlintDiagnostic], Malformed]:
    report = yield from Json(OxlintReport).parse(text)
    return FrozenList[OxlintDiagnostic](oxlint_diagnostics(report))


def lint_diagnostic(item: OxlintItem) -> staleness.Diagnostic:
    return staleness.Diagnostic(
        filename=item.get("filename"),
        message=item.get("message"),
        code=item.get("code"),
        help=item.get("help"),
    )


def lint_report(report: OxlintReport) -> LintReport:
    return LintReport(
        diagnostics=FrozenList(
            lint_diagnostic(item) for item in report.get("diagnostics")
        ),
    )


@std.result.do
def read_lint_report(text: str) -> std.result.Steps[LintReport, Malformed]:
    report = yield from Json(OxlintReport).parse(text)
    return lint_report(report)


class KnipItem(TypedDict, extra_items=JsonValue):
    name: str
    namespace: NotRequired[str]
    line: NotRequired[int]


type KnipIssues = FrozenList[KnipItem] | FrozenList[FrozenList[KnipItem]]


class KnipFile(TypedDict, extra_items=KnipIssues):
    file: str


class KnipJson(TypedDict, extra_items=JsonValue):
    issues: FrozenList[KnipFile]


def knip_items(
    item: KnipItem | Iterable[KnipItem],
) -> TypeIs[Iterable[KnipItem]]:
    return not isinstance(item, dict)


def knip_group(item: KnipItem | Iterable[KnipItem]) -> Iterator[KnipSymbol]:
    symbols = item if knip_items(item) else (item,)
    return (
        KnipSymbol(
            name=symbol.get("name"),
            namespace=symbol.get("namespace"),
            line=symbol.get("line"),
        )
        for symbol in symbols
    )


def knip_groups(
    kind: str,
    *,
    items: str | KnipIssues,
) -> Iterator[FrozenList[KnipSymbol]]:
    match items:
        case str():
            return
        case _:
            if kind == "owners":
                return
            yield from (
                group
                for item in items
                if (group := FrozenList(knip_group(item)))
            )


def knip_row(row: KnipFile) -> KnipRow:
    path = normalized(row.get("file"))
    return KnipRow(
        file=PurePosixPath(path),
        issues=FrozenOrderedDict(
            (kind, groups)
            for kind, items in row.items()
            if (groups := FrozenList(knip_groups(kind, items=items)))
        ),
    )


def knip_rows(report: KnipJson) -> Iterator[KnipRow]:
    return map(knip_row, report.get("issues"))


@std.result.do
def decoded_knip(text: str) -> std.result.Steps[FrozenList[KnipRow], Malformed]:
    report = yield from Json(KnipJson).parse(text)
    return FrozenList[KnipRow](knip_rows(report))


def unlocked(_standards: str, *, pins: Pins) -> str | None:
    return lock_problem(HOME / TOOLS, pins=pins)


def lock_problem(folder: Path, *, pins: Pins) -> str | None:
    lock = folder / LOCK
    match result := catching(OSError)(lock.read_text)(encoding="utf-8"):
        case Err(error):
            return f"{lock}: {error}"
        case _:
            text = result.value
    match decoded := Json(ToolsLock).parse(text):
        case Err(error):
            return f"{lock}: {error.message}"
        case _:
            mismatch = lock_mismatch(lock_of(decoded.value), pins=pins)
    fix = (
        f"set the version in {folder / MANIFEST} and run npm install"
        f" --package-lock-only --prefix {folder}"
    )
    return mismatch and f"{lock} {mismatch}; fix: {fix}"


def tools_folder(context: Context) -> Path:
    lock: Path = HOME / TOOLS / LOCK
    digest = sha256(lock.read_bytes()).hexdigest()[:16]
    return cache_root(context.environment) / "typescript-tools" / digest


def raced(folder: Path, *, error: OSError) -> None:
    if not folder.is_dir():
        raise error


def renamed(fresh: Path, *, folder: Path) -> None:
    match result := catching(OSError)(fresh.rename)(folder):
        case Ok():
            return
        case _:
            raced(folder, error=result.error)


def carried(source: Path, *, target: Path, name: str) -> None:
    _ = (target / name).write_bytes((source / name).read_bytes())


def installed_tools(context: Context, *, log: Path) -> Path | Verdict:
    folder = tools_folder(context)
    if folder.is_dir():
        return folder
    npm = context.tools.locate(
        ProgramLookup(program="npm", environment=context.environment),
    )
    if npm is None:
        return NO_NPM
    folder.parent.mkdir(parents=True, exist_ok=True)
    source = HOME / TOOLS
    with TemporaryDirectory(
        prefix=f"{folder.name}.", dir=folder.parent
    ) as directory:
        fresh = Path(directory)
        carried(source, target=fresh, name=MANIFEST)
        carried(source, target=fresh, name=LOCK)
        install = (npm, "ci", "--prefix", str(fresh), "--no-audit", "--no-fund")
        if appended(
            context,
            argv=(*install, "--loglevel=error"),
            log=log,
            cwd=str(fresh),
        ):
            return Verdict(
                status=Failed(reason=Reason(text=f"npm ci of {TOOLS} failed")),
            )
        renamed(fresh, folder=folder)
    return folder


def standard_folder(_context: Context) -> Path:
    return HOME / STANDARD


def own(context: Context) -> bool:
    project: Path = context.project
    standard: Path = standard_folder(context)
    return project.resolve() == standard.resolve()


def project_paths(context: Context) -> Iterator[PurePosixPath]:
    skipped = OWN_PARTS if own(context) else ()
    return (
        entry.path
        for entry in project_entries(context.snapshot)
        if not entry.path.as_posix().startswith(skipped)
    )


def format_paths(context: Context) -> Iterator[PurePosixPath]:
    return (path for path in project_paths(context) if path.name not in LOCKS)


def format_configs(context: Context) -> Iterator[str]:
    project: Path = context.project
    return (name for name in format_scopes.CONFIGS if (project / name).exists())


def decoded_manifests(
    found: OrderedMapping[PurePosixPath, str],
) -> Manifests:
    return FrozenOrderedDict(
        (path, schemas.decode_package(text)) for path, text in found.items()
    )


@std.result.do
def manifests_at(
    root: Path,
    *,
    paths: Iterable[PurePosixPath],
) -> std.result.Steps[Manifests, Malformed]:
    texts = yield from readable_texts(root, paths=paths)
    return decoded_manifests(texts)


def project_listing(taken: Snapshot) -> FrozenList[File]:
    entries = project(taken)
    return FrozenList(files(entries))


@std.result.do
def manifests(
    context: Context,
    *,
    listing: OrderedSequence[File],
) -> std.result.Steps[Manifests, Malformed]:
    if not any(
        file.path == MANIFEST_PATH and file.mode in REGULAR for file in listing
    ):
        return FrozenOrderedDict()
    text = yield from readable(context.project, path=MANIFEST_PATH)
    manifest = schemas.decode_package(text) if text is not None else None
    members = format_scopes.member_manifests(listing, manifest=manifest)
    texts = yield from readable_texts(
        context.project, paths=(MANIFEST_PATH, *members)
    )
    return decoded_manifests(texts)


@std.result.do
def formatting(context: Context) -> std.result.Steps[Formatting, Malformed]:
    match context.snapshot:
        case Ok(taken) if not (
            own(context) or next(format_configs(context), None)
        ):
            listing = project_listing(taken)
            found = yield from manifests(context, listing=listing)
            return workspace_format(listing, manifests=found)
        case _:
            return Formatting()


@catching(OSError)
def tools_for_check(context: Context, *, check: str) -> Path | Verdict:
    return installed_tools(context, log=log_of(context, name=check))


def prepared_tools(context: Context, *, check: str) -> Path | Verdict:
    if (
        context.tools.locate(
            ProgramLookup(program="node", environment=context.environment),
        )
        is None
    ):
        return NO_NODE
    match result := tools_for_check(context, check=check):
        case Err(error):
            return Verdict(status=Failed(reason=Reason(text=str(error))))
        case _:
            return result.value


def logged_lines(context: Context, *, name: str) -> FrozenList[str]:
    report: Path = context.logs / name
    text = report.read_bytes().decode(errors="replace")
    return FrozenList(text.splitlines())


def shown_failure(
    context: Context,
    *,
    check: str,
    output: Path,
) -> Verdict:
    shown(context, check=check, output=output)
    return FAILED


@failing(Verdict)
def completed(status: int, *, report: Path) -> int | Verdict:
    if status > 1 or not report.is_file():
        return FAILED
    return status


@std.result.do
def read_or_empty(
    root: Path,
    *,
    path: PurePath,
) -> std.result.Steps[str, Malformed]:
    def empty_if_missing(text: str | None) -> str:
        return text or ""

    text = yield from readable(root, path=path)
    return empty_if_missing(text)


def oxfmt(
    context: Context,
    *,
    tools: Path,
    flag: str,
    paths: Iterable[PurePosixPath],
) -> FrozenList[str]:
    configs = FrozenList(format_configs(context))
    config = format_scopes.config_flags(
        configs,
        standard=(standard_folder(context) / OXFMT_CONFIG).as_posix(),
    )
    return FrozenList((
        "node",
        (tools / "node_modules/oxfmt/bin/oxfmt").as_posix(),
        flag,
        "--no-error-on-unmatched-pattern",
        *config,
        *(path.as_posix() for path in paths),
    ))


def formatted(
    context: Context,
    *,
    owners: OrderedMapping[PurePosixPath, str],
    selected: Iterable[str],
) -> Verdict:
    paths = format_scopes.selected_paths(
        format_paths(context),
        owners=owners,
        selected=selected,
    )
    if not paths:
        return Verdict(status=Passed())
    match tools := prepared_tools(context, check="format"):
        case Verdict():
            return tools
        case _:
            status = into(
                context,
                check="format",
                name="oxfmt.txt",
                argv=oxfmt(
                    context, tools=tools, flag="--list-different", paths=paths
                ),
            )
    shown(context, check="format", output=context.logs / "oxfmt.txt")
    unformatted = tool_output.unformatted(
        PurePosixPath(normalized(line))
        for line in logged_lines(context, name="oxfmt.txt")
        if line
    )
    return exited(
        status,
        missing=NO_NODE,
        findings=FrozenList(unformatted),
    )


def unready(verdict: Verdict) -> Malformed:
    reason = reason_of(verdict.status)
    if reason is None:
        return Malformed(message="oxfmt is not ready")
    fix = f"; fix: {reason.fix}" if reason.fix else ""
    return Malformed(message=f"{reason.text}{fix}")


def formatted_text(
    context: Context,
    /,
    *,
    path: PurePosixPath,
    text: str,
) -> Result[str, Malformed]:
    match tools := prepared_tools(context, check="format"):
        case Verdict():
            return Err(unready(tools))
        case _:
            return piped(
                context,
                argv=oxfmt(
                    context,
                    tools=tools,
                    flag=f"--stdin-filepath={path}",
                    paths=(),
                ),
                text=text,
            )


def reformatted(context: Context) -> Verdict:
    paths = FrozenList(format_paths(context))
    if not paths:
        return Verdict(status=Passed())
    match tools := prepared_tools(context, check="format"):
        case Verdict():
            return tools
        case _:
            status = into(
                context,
                check="format",
                name="oxfmt.txt",
                argv=oxfmt(context, tools=tools, flag="--write", paths=paths),
            )
    shown(context, check="format", output=context.logs / "oxfmt.txt")
    return exited(status, missing=NO_NODE)


COMPILED: Final = nearest(COMPILER)
MANIFESTED: Final = nearest(MANIFEST)
LOCKED: Final = at_root(LOCK)
FAST_CHECK_KEYS: Final = FrozenList((
    LOCKED,
    nearest(MANIFEST, "workspaces"),
    Config(file=Everywhere(), under=setting_path("dependencies", "fast-check")),
    Config(
        file=Everywhere(), under=setting_path("devDependencies", "fast-check")
    ),
))
LAYERS: Final = FrozenList(
    Config(file=Everywhere(), under=under)
    for under in (
        setting_path("name"),
        setting_path(*layering.LAYER.split(".")),
    )
)
LINT: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((COMPILED, MANIFESTED, *LAYERS, EXCEPTED)),
    tool="oxlint",
    configs=config_names(OXLINT, COMPILER),
)
TYPES_UNITS: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((COMPILED, LOCKED)),
    tool="tsgo",
    configs=config_names(COMPILER),
)
UNUSED_UNITS: Final = Units(
    config=FrozenList((MANIFESTED, LOCKED, EXCEPTED)),
    tool="knip",
)


def format_check(context: Context) -> Check:
    match found := formatting(context):
        case Err(error):
            return Check(
                name="format",
                run=Verdict(status=Failed(reason=Reason(text=error.message))),
                checkers=checkers_of(formatted),
            )
        case _:
            scoped = found.value
    paths = FrozenOrderedSet(format_paths(context))
    return Check(
        name="format",
        run=partial(defer(formatted), owners=scoped.owners),
        checkers=checkers_of(formatted),
        units=Units(
            grain=PerFile(files=Matching(wanted=partial(contains, paths))),
            tool="oxfmt",
        ),
        tools=FrozenList(("OXFMT",)),
        options=CheckOptions(toolchain=Toolchain.PINNED),
        fix=Whole(run=defer(reformatted)),
    )


def compiler_config(context: Context) -> Path:
    config: Path = context.logs / COMPILER
    if config.is_file():
        return config
    project: Path = context.project
    root = project.resolve().as_posix()
    base = standard_folder(context) / "tsconfig.base.json"
    line = merged(
        f"{root}/{COMPILER}",
        standard_config=base.as_posix(),
        type_roots=f"{root}/node_modules/@types",
    )
    _ = config.write_text(f"{line}\n", encoding="utf-8")
    return config


def effect_tsgo(context: Context, *, tools: Path) -> FrozenList[str]:
    return FrozenList((
        "node",
        (tools / "node_modules/@effect/tsgo/dist/effect-tsgo.cjs").as_posix(),
        f"tsc@{context.pins.TYPESCRIPT}",
        "-p",
        compiler_config(context).as_posix(),
    ))


def typed(context: Context) -> Verdict:
    match tools := prepared_tools(context, check="types"):
        case Verdict():
            return tools
        case _:
            status = into(
                context,
                check="types",
                name="effect-tsgo.txt",
                argv=effect_tsgo(context, tools=tools),
            )
    shown(context, check="types", output=context.logs / "effect-tsgo.txt")
    diagnostics = tool_output.compiled(
        logged_lines(context, name="effect-tsgo.txt"),
    )
    return exited(
        status,
        missing=NO_NODE,
        findings=FrozenList(diagnostics),
    )


@catching(OSError)
def oxlint_folder(context: Context, *, run: Path) -> Path:
    source = standard_folder(context)
    _ = (run / MANIFEST).write_bytes(b'{"type": "module"}\n')
    _ = (run / OXLINT).write_bytes((source / OXLINT).read_bytes())
    (run / SHELL).mkdir()
    plugin = Path(SHELL) / "oxlint-test-inputs.config.mjs"
    _ = (run / plugin).write_bytes((source / plugin).read_bytes())
    for name in ("oxlint-inspection.config.mjs", "oxlint-settings.config.mjs"):
        _ = (run / name).write_bytes((source / SHELL / name).read_bytes())
    return run


@final
@stateful
class OxlintRun:
    context: Context
    tools: Path
    run: Path
    check: str


def oxlint_argv(
    oxlint: OxlintRun,
    *,
    flags: Iterable[str],
    virtual: str,
    source: str,
) -> FrozenList[str]:
    return FrozenList((
        "node",
        (
            standard_folder(oxlint.context) / SHELL / "oxlint-run.config.mjs"
        ).as_posix(),
        (oxlint.run / OXLINT).as_posix(),
        (oxlint.tools / "node_modules/oxlint/bin/oxlint").as_posix(),
        virtual,
        source,
        *flags,
    ))


def prepared(
    oxlint: OxlintRun,
    *,
    config: str,
    flags: Iterable[str],
) -> FrozenList[str]:
    project: Path = oxlint.context.project
    root = project.resolve()
    virtual = (root / f".standards-{oxlint.run.name}.config.mjs").as_posix()
    return oxlint_argv(
        oxlint,
        flags=(f"--config={virtual}", *flags),
        virtual=virtual,
        source=config,
    )


def reported(
    oxlint: OxlintRun,
    *,
    output: Path,
    argv: Iterable[str],
    env: OrderedMapping[str, str] | None = None,
) -> int:
    context = oxlint.context
    log = log_of(context, name=oxlint.check)
    return captured(context, argv=argv, output=output, log=log, env=env)


def printed(oxlint: OxlintRun, *, output: Path, argv: Iterable[str]) -> int:
    status = reported(oxlint, output=output, argv=argv)
    if status:
        shown(oxlint.context, check=oxlint.check, output=output)
    return status


def shown(context: Context, *, check: str, output: Path) -> None:
    log: Path = log_of(context, name=check)
    with log.open("ab") as written:
        _ = written.write(output.read_bytes())


def written_out(writes: OrderedMapping[str, str]) -> None:
    for path, text in writes.items():
        _ = Path(path).write_bytes(text.encode())


def inspection_outcome(
    text: str,
    *,
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    return oxlint_validate(
        payloads.decode_inspection(text), exceptions=exceptions
    )


def rejected(context: Context, *, inspection: Path) -> Verdict:
    if not inspection.is_file():
        return FAILED

    @std.result.do
    def validate_inspection() -> Generator[
        Err[Malformed, object], None, Outcome
    ]:
        text = yield from read_or_empty(context.project, path=inspection)
        exceptions = yield from exceptions_at(context.project)
        outcome = yield from inspection_outcome(text, exceptions=exceptions)
        return outcome

    validated = ruled(
        context,
        check="exceptions",
        judge=validate_inspection,
    )
    return Verdict(status=Failed(), findings=validated.findings)


def typescript_template(name: str) -> str:
    template = PACKAGE / STANDARD / "fixtures" / "web-templates" / name
    return template.read_text(encoding="utf-8")


def oxlint_templates() -> OxlintTemplates:
    return OxlintTemplates(
        imports=typescript_template("oxlint-imports.ts"),
        inspection=typescript_template("oxlint-inspection.ts"),
        layer=typescript_template("oxlint-layer.ts"),
        active=typescript_template("oxlint-active.ts"),
    )


def stryker_templates() -> StrykerTemplates:
    return StrykerTemplates(
        config_import=typescript_template("stryker-import.ts"),
        json_import=typescript_template("stryker-json-import.ts"),
        profile=typescript_template("stryker-profile.ts"),
        wrapper=typescript_template("stryker.ts"),
    )


def resolved(
    oxlint: OxlintRun,
    *,
    paths: OrderedSequence[PurePosixPath],
) -> Verdict:
    context = oxlint.context
    logs = context.logs
    inspection = logs / "oxlint.inspection.json"
    standard = (oxlint.run / OXLINT).as_posix()
    setup = OxlintSetup(
        config=(context.project / OXLINT).as_posix(),
        cwd=context.project.as_posix(),
        standard=standard,
    )
    written = oxlint_inspected(
        setup, inspection=inspection, templates=oxlint_templates()
    )
    written_out(written.writes)
    (generated,) = written.lines
    project_config = logs / "oxlint.project.json"
    standard_config = logs / "oxlint.standard.json"
    status = printed(
        oxlint,
        output=project_config,
        argv=prepared(oxlint, config=generated, flags=("--print-config",)),
    ) or printed(
        oxlint,
        output=standard_config,
        argv=oxlint_argv(
            oxlint,
            flags=("--print-config", "-c", standard),
            virtual="",
            source="",
        ),
    )
    if status == NOT_STARTED:
        return NO_NODE
    if status:
        return rejected(context, inspection=inspection)
    return policies.checked_policy(
        context,
        standard=STANDARD_POLICY,
        paths=paths,
        resolved=FrozenOrderedDict.of({
            OXLINT: project_config.as_posix(),
            f"{OXLINT}#inspection": inspection.as_posix(),
            f"{STANDARD}/{OXLINT}": standard_config.as_posix(),
        }),
    )


def project_oxlint(context: Context) -> bool:
    config: Path = context.project / OXLINT
    return not own(context) and config.exists()


def unavailable_folder(error: OSError) -> Verdict:
    return Verdict(status=Failed(reason=Reason(text=str(error))))


@do
def oxlinted(
    context: Context,
    *,
    check: str,
    judge: Callable[[OxlintRun], Verdict | Result[Verdict, Verdict]],
) -> Steps[Verdict, Verdict, Scope]:
    match tools := (
        yield from offload(partial(prepared_tools, context, check=check))
    ):
        case Verdict():
            return tools
        case _:
            pass
    run = yield from temp_directory(prefix="run.", inside=tools).failing_as(
        unavailable_folder
    )
    folder = yield from offload(
        partial(oxlint_folder, context, run=run)
    ).failing_as(unavailable_folder)
    oxlint = OxlintRun(context=context, tools=tools, run=folder, check=check)
    verdict = yield from offload(partial(judge, oxlint))
    return verdict


def excepted(context: Context) -> Effect[Verdict, Never, Scope]:
    paths = FrozenList(project_paths(context)) or listed(
        context.snapshot, globs=("*",)
    )
    if not project_oxlint(context):
        return offload(
            partial(
                policies.checked_policy,
                context,
                standard=STANDARD_POLICY,
                paths=paths,
            )
        )
    return oxlinted(
        context,
        check="exceptions",
        judge=partial(resolved, paths=paths),
    ).merged()


def script_paths(context: Context) -> Iterator[PurePosixPath]:
    return (
        path
        for path in project_paths(context)
        if any(fnmatchcase(path.as_posix(), glob) for glob in SCRIPTS)
    )


def tsx_config(context: Context) -> Path:
    source: Path = HOME / RULES_FOLDER
    folder: Path = context.logs / "rules-tsx"
    rules = folder / "rules"
    rules.mkdir(parents=True, exist_ok=True)
    for rule in sorted((source / "rules").glob("*.yml")):
        twin = tsx_twin(rule.read_bytes().decode())
        _ = (rules / rule.name).write_bytes(twin.encode())
    config = folder / SGCONFIG
    _ = config.write_bytes((source / SGCONFIG).read_bytes())
    return config


def rule_scans(context: Context) -> FrozenList[scanning.Scan]:
    scripts = FrozenOrderedSet(script_paths(context))
    return FrozenList((
        scanning.Scan(
            config=HOME / RULES_FOLDER / SGCONFIG,
            files=scripts,
            item_matching=scanning.ItemMatching.NAMED,
        ),
        scanning.Scan(
            config=tsx_config(context),
            files=FrozenOrderedSet(
                path for path in scripts if path.suffix == ".tsx"
            ),
            item_matching=scanning.ItemMatching.UNNAMED,
        ),
    ))


def layered(
    context: Context,
    *,
    scripts: Iterable[PurePosixPath],
) -> Result[Outcome, Malformed]:
    code = layering.code(scripts)

    def listing_for(found: Manifests) -> Result[Outcome, Malformed]:
        return layering.run(
            code, manifests=found, listing_kind=layering.LayerListing.ALL
        )

    match manifests_at(context.project, paths=layering.manifests(code)):
        case std.result.Ok(sources):
            return listing_for(sources)
        case failure:
            return std.result.Err(failure.error)


def layer_map(
    context: Context,
    *,
    check: str,
    scripts: Iterable[PurePosixPath],
) -> Path | Verdict:
    layers: Path = context.logs / "layers.json"
    if layers.is_file():
        return layers
    match found := accepted(
        context,
        check=check,
        judge=partial(layered, context, scripts=scripts),
    ):
        case Verdict():
            return found
        case _:
            _ = layers.write_text(
                "".join(f"{line}\n" for line in found.lines),
                encoding="utf-8",
            )
    return layers


@failing(Verdict)
def compiler_scope(oxlint: OxlintRun) -> Iterator[str] | Verdict:
    context = oxlint.context
    compiler = (*effect_tsgo(context, tools=oxlint.tools), "--pretty", "false")
    logs = context.logs
    scope = FrozenOrderedDict.of({
        "--listFilesOnly": logs / "compiler-files.txt",
        "--showConfig": logs / "compiler-resolved.json",
    })
    for flag, output in scope.items():
        status = reported(oxlint, output=output, argv=(*compiler, flag))
        if status != 0:
            return (
                NO_NODE
                if status == NOT_STARTED
                else shown_failure(context, check=oxlint.check, output=output)
            )
    return (path.as_posix() for path in scope.values())


def launcher_of(context: Context, *, launch: Launch, program: str) -> str:
    launcher: Path = context.logs / "tsgolint"
    settings = Path(f"{launcher}.json")
    configuration = dumps(asdict(launch))
    _ = settings.write_text(configuration, encoding="utf-8")
    _ = launcher.write_text(f"#!{program}\n", encoding="utf-8")
    launcher.chmod(0o755)
    return launcher.as_posix()


@failing(Verdict)
def tsgolint_launcher(context: Context) -> str | Verdict:
    scripts = FrozenOrderedDict.of({"PATH": str(Path(executable).parent)})
    return context.tools.locate(
        ProgramLookup(program=TSGOLINT, environment=scripts),
    ) or Verdict(
        status=Skipped(
            reason=Reason(
                text=f"{TSGOLINT} not installed",
                fix="reinstall standards-typescript in the environment that runs checks",
            ),
        ),
    )


@std.result.do
def type_aware(
    oxlint: OxlintRun,
    *,
    tsgolint: str,
) -> Generator[Err[Verdict, object], None, FrozenOrderedDict[str, str]]:
    context = oxlint.context
    compiler: Path = context.project / COMPILER
    if not compiler.is_file():
        return FrozenOrderedDict.of({TSGOLINT_PATH: tsgolint})
    launcher = yield from (tsgolint_launcher(context))
    included, resolved = yield from (compiler_scope(oxlint))
    launch = Launch(
        binary=tsgolint,
        merged=compiler_config(context).as_posix(),
        included=included,
        resolved=resolved,
    )
    return FrozenOrderedDict.of({
        TSGOLINT_PATH: launcher_of(context, launch=launch, program=launcher),
    })


@failing(Verdict)
def tsgolint_binary(oxlint: OxlintRun) -> str | Verdict:
    output: Path = oxlint.context.logs / "tsgolint.path"
    argv = ("node", "-p", RESOLVE_TSGOLINT)
    done = invoked(oxlint.context, argv=argv, cwd=str(oxlint.tools))
    kept(output, text=done.stdout, mode="wb")
    kept(log_of(oxlint.context, name=oxlint.check), text=done.stderr)
    if done.status == NOT_STARTED:
        return NO_NODE
    if done.status:
        return Verdict(
            status=Failed(
                reason=Reason(
                    text=f"tsgolint is not installed in {oxlint.tools}",
                ),
            ),
        )
    return output.read_text(encoding="utf-8").strip()


@std.result.do
def configured_oxlint(
    context: Context,
    *,
    setup: OxlintSetup,
    purpose: ConfigPurpose,
) -> Generator[Err[Malformed, object], None, Outcome]:
    found = yield from readable_texts(
        context.project, paths=oxlint_paths(setup)
    )
    declared = yield from manifests_at(
        context.project,
        paths=layering.manifests(setup.files),
    )
    read = OxlintRead(
        texts=found,
        manifests=FrozenOrderedDict(declared.items()),
    )
    exceptions = yield from exceptions_at(context.project)
    outcome = yield from oxlint_config(
        setup,
        read=read,
        templates=oxlint_templates(),
        exceptions=exceptions,
        purpose=purpose,
    )
    return outcome


@failing(Verdict)
def lint_configs(
    context: Context,
    *,
    setup: OxlintSetup,
    purpose: ConfigPurpose = ConfigPurpose.CHECK,
) -> FrozenList[str] | Verdict:
    found = accepted(
        context,
        check="lint",
        judge=partial(configured_oxlint, context, setup=setup, purpose=purpose),
    )
    return found if isinstance(found, Verdict) else found.lines


def oxlint_report(
    oxlint: OxlintRun,
    *,
    name: str,
    argv: Iterable[str],
    env: OrderedMapping[str, str] | None = None,
) -> Outcome | Verdict:
    output: Path = oxlint.context.logs / name
    status = reported(oxlint, output=output, argv=argv, env=env)
    if status == NOT_STARTED:
        return NO_NODE
    decoded = decoded_oxlint(output.read_bytes().decode(errors="replace"))
    match found := tool_output.oxlint(
        decoded,
        status=status,
    ):
        case Err():
            shown(oxlint.context, check=oxlint.check, output=output)
            return FAILED
        case _:
            return found.value


@failing(Verdict)
def audit_report(
    oxlint: OxlintRun,
    *,
    names: tuple[str, str],
    config: str,
    scripts: OrderedSequence[PurePosixPath],
    env: OrderedMapping[str, str] | None = None,
) -> tuple[Path, Path] | Verdict:
    logs = oxlint.context.logs
    report, scope = (logs / name for name in names)
    unmatched = "--no-error-on-unmatched-pattern"
    if reported(
        oxlint,
        output=scope,
        argv=prepared(
            oxlint,
            config=config,
            flags=(
                "--debug=files",
                unmatched,
                *(path.as_posix() for path in scripts),
            ),
        ),
    ):
        return FAILED
    status = reported(
        oxlint,
        output=report,
        argv=prepared(
            oxlint,
            config=config,
            flags=(
                "--format=json",
                unmatched,
                *(path.as_posix() for path in scripts),
            ),
        ),
        env=env,
    )
    if status > 1:
        return shown_failure(oxlint.context, check=oxlint.check, output=report)
    return report, scope


@failing(Verdict)
def untyped_rules(oxlint: OxlintRun, *, config: str) -> Path | Verdict:
    rules = oxlint.context.logs / "oxlint-rules.json"
    if printed(
        oxlint,
        output=rules,
        argv=prepared(
            oxlint,
            config=config,
            flags=("--rules", "--format=json"),
        ),
    ):
        return FAILED
    return rules


@final
@record
class AuditPaths:
    main: tuple[Path, Path]
    imports: tuple[Path, Path] | None
    rules: Path | None


def listed_paths(text: str) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet(
        PurePosixPath(normalized(line)) for line in text.splitlines() if line
    )


@std.result.do
def audit_of(
    root: Path,
    *,
    paths: tuple[Path, Path],
) -> Generator[Err[Malformed, object], None, Audit]:
    report, scope = paths
    text = yield from read_or_empty(root, path=report)
    listed = yield from read_or_empty(root, path=scope)
    return Audit(
        report=read_lint_report(text),
        scope=FrozenOrderedSet(listed_paths(listed)),
    )


def lint_audit(
    main: Audit,
    *,
    imports: Audit | None,
    rules: str | None,
) -> LintAudit:
    return LintAudit(
        main=main,
        imports=imports,
        untyped_rules=payloads.decode_lint_rules(rules)
        if rules is not None
        else None,
    )


@std.result.do
def stale_lint(
    context: Context,
    *,
    paths: AuditPaths,
    scripts: OrderedSequence[PurePosixPath],
) -> Generator[Err[Malformed, object], None, Outcome]:
    root = context.project
    rules = (
        (yield from readable(root, path=paths.rules)) if paths.rules else None
    )
    main = yield from audit_of(root, paths=paths.main)
    imports = (
        (yield from audit_of(root, paths=paths.imports))
        if paths.imports
        else None
    )
    audit = lint_audit(main, imports=imports, rules=rules)
    exceptions = yield from exceptions_at(root)
    outcome = yield from staleness.lint(
        audit, files=scripts, exceptions=exceptions
    )
    return outcome


@failing(Verdict)
def audit_globs(
    context: Context,
    *,
    check: str,
    family: str,
) -> FrozenList[str] | Verdict:
    @std.result.do
    def stale_globs() -> Generator[Err[Malformed, object], None, Outcome]:
        exceptions = yield from exceptions_at(context.project)
        return Outcome(
            lines=FrozenList(staleness.globs(family, exceptions=exceptions))
        )

    found = accepted(
        context,
        check=check,
        judge=stale_globs,
    )
    return found if isinstance(found, Verdict) else found.lines


@std.result.do
def audit_paths(
    oxlint: OxlintRun,
    *,
    setup: OxlintSetup,
    configs: OrderedSequence[str],
    scripts: OrderedSequence[PurePosixPath],
    env: OrderedMapping[str, str],
) -> Generator[Err[Verdict, object], None, AuditPaths]:
    main, *imports = configs
    reported = yield from (
        audit_report(
            oxlint,
            names=("oxlint-audit.json", "oxlint-audit-files"),
            config=main,
            scripts=scripts,
            env=env,
        )
    )
    if imports:
        config, *_ = imports
        imported = yield from audit_report(
            oxlint,
            names=("oxlint-audit-imports.json", "oxlint-audit-import-files"),
            config=config,
            scripts=scripts,
        )
    else:
        imported = None
    if setup.analysis is OxlintAnalysis.SYNTAX:
        rules = yield from untyped_rules(oxlint, config=main)
    else:
        rules = None
    return AuditPaths(main=reported, imports=imported, rules=rules)


@std.result.do
def audited(
    oxlint: OxlintRun,
    *,
    setup: OxlintSetup,
    scripts: OrderedSequence[PurePosixPath],
    env: OrderedMapping[str, str],
) -> Generator[Err[Verdict, object], None, Outcome | Verdict]:
    context = oxlint.context
    globs = yield from (audit_globs(context, check="lint", family="lint"))
    if not globs:
        return Outcome()
    configs = yield from (
        lint_configs(context, setup=setup, purpose=ConfigPurpose.AUDIT)
    )
    paths = yield from audit_paths(
        oxlint,
        setup=setup,
        configs=configs,
        scripts=scripts,
        env=env,
    )
    stale = stale_lint(context, paths=paths, scripts=scripts)
    return applied(context, check="lint", result=stale)


@std.result.do
def lint_run(
    oxlint: OxlintRun,
    *,
    scripts: OrderedSequence[PurePosixPath],
) -> Generator[Err[Verdict, object], None, Verdict]:
    context = oxlint.context
    tsgolint = yield from (tsgolint_binary(oxlint))
    compiler: Path = context.project / COMPILER
    typed = compiler.is_file()
    folder = context.project if project_oxlint(context) else oxlint.run
    setup = OxlintSetup(
        config=(folder / OXLINT).as_posix(),
        cwd=context.project.as_posix(),
        standard=(oxlint.run / OXLINT).as_posix(),
        files=FrozenList(scripts),
        analysis=OxlintAnalysis.TYPE_AWARE if typed else OxlintAnalysis.SYNTAX,
    )
    configs = yield from (lint_configs(context, setup=setup))
    env = yield from type_aware(oxlint, tsgolint=tsgolint)
    main, *imports = configs
    reports = (
        oxlint_report(
            oxlint,
            name="oxlint.json",
            argv=prepared(
                oxlint,
                config=main,
                flags=("--format=json", *(path.as_posix() for path in scripts)),
            ),
            env=env,
        ),
        *(
            oxlint_report(
                oxlint,
                name="oxlint-imports.json",
                argv=prepared(
                    oxlint,
                    config=config,
                    flags=(
                        "--format=json",
                        "--no-error-on-unmatched-pattern",
                        *(path.as_posix() for path in scripts),
                    ),
                ),
            )
            for config in imports[:1]
        ),
    )
    audit = audited(oxlint, setup=setup, scripts=scripts, env=env)
    found = audit.merged().value
    return combined(context, check="lint", parts=FrozenList((*reports, found)))


def combined(
    context: Context,
    *,
    check: str,
    parts: OrderedSequence[Outcome | Verdict],
) -> Verdict:
    verdicts = FrozenList(part for part in parts if isinstance(part, Verdict))
    skipped = next(
        (part for part in verdicts if isinstance(part.status, Skipped)),
        None,
    )
    if skipped is not None:
        return skipped
    outcomes = FrozenList(part for part in parts if isinstance(part, Outcome))
    joined = told(context, check=check, outcome=tool_output.joined(outcomes))
    failed = next(iter(verdicts), None)
    if failed is not None:
        return replace(failed, findings=joined.findings)
    return joined


def linted(context: Context) -> Effect[Verdict, Never, Scope]:
    scripts = FrozenList(script_paths(context))
    if not scripts:
        return settled(Ok(Verdict(status=Passed())))
    return oxlinted(
        context,
        check="lint",
        judge=partial(lint_run, scripts=scripts),
    ).merged()


@catching(OSError)
def stryker_fallback(context: Context) -> FrozenList[PurePosixPath]:
    root: Path = context.project
    if (
        any((root / name).exists() for name in STRYKER_CONFIGS)
        or not (root / "node_modules/@stryker-mutator/core").exists()
    ):
        return FrozenList()
    target = root / STRYKER_FALLBACK
    target.parent.mkdir(parents=True, exist_ok=True)
    standard: Path = standard_folder(context)
    source = standard / "stryker.config.json"
    _ = target.write_bytes(source.read_bytes())
    return FrozenList((PurePosixPath(STRYKER_FALLBACK),))


@std.result.do
def knip_written(
    setup: knip.KnipSetup,
    *,
    root: Path,
) -> Generator[Err[Malformed, object], None, Outcome]:
    found = yield from readable_texts(root, paths=knip.FILES)
    exceptions = yield from exceptions_at(root)
    records = schemas.staged(DECODERS, want=partial(knip.wanted, found))
    outcome = yield from knip.run(
        setup,
        texts=found,
        exceptions=exceptions,
        records=records,
    )
    return outcome


@final
@stateful
class KnipRun:
    context: Context
    tools: Path
    check: str


def knip_config(
    knip_run: KnipRun,
    *,
    mode: KnipMode,
    purpose: ConfigPurpose,
) -> str | Verdict:
    context = knip_run.context
    match result := stryker_fallback(context):
        case Err(error):
            return Verdict(status=Failed(reason=Reason(text=str(error))))
        case _:
            fallbacks = result.value
    setup = knip.KnipSetup(mode=mode, fallbacks=fallbacks, purpose=purpose)
    match found := applied(
        context,
        check=knip_run.check,
        result=knip_written(setup, root=context.project),
    ):
        case Verdict():
            return found
        case _:
            (config,) = found.lines
    return config


def knip_ran(
    knip_run: KnipRun,
    *,
    report: Path,
    mode: KnipMode,
    flags: Iterable[str],
    purpose: ConfigPurpose = ConfigPurpose.CHECK,
) -> int | Verdict:
    context = knip_run.context
    config = knip_config(knip_run, mode=mode, purpose=purpose)
    match config:
        case Verdict():
            return config
        case _:
            report.unlink(missing_ok=True)
    logged = report.with_suffix(".txt")
    logged.unlink(missing_ok=True)
    hints = report.with_suffix(HINTS_SUFFIX)
    hints.unlink(missing_ok=True)
    reporter = (standard_folder(context) / KNIP_HINTS).as_posix()
    status = appended(
        context,
        argv=(
            "node",
            (knip_run.tools / "node_modules/knip/bin/knip.js").as_posix(),
            "--no-progress",
            *flags,
            "--reporter",
            "json",
            "--output-file",
            f"json={report.as_posix()}",
            "--reporter",
            reporter,
            "--output-file",
            f"{reporter}={hints.as_posix()}",
            "--config",
            config,
        ),
        log=logged,
    )
    if status == NOT_STARTED:
        return NO_NODE
    shown(context, check=knip_run.check, output=logged)
    return completed(status, report=report).merged().value


def knip_reported(
    knip_run: KnipRun,
    *,
    name: str,
    mode: KnipMode,
    flags: Iterable[str],
) -> Outcome | Verdict:
    context = knip_run.context
    report = context.logs / f"{name}.json"
    match status := knip_ran(
        knip_run,
        report=report,
        mode=mode,
        flags=("--reporter", "symbols", *flags),
    ):
        case Verdict():
            return status
        case _:
            match read_or_empty(context.project, path=report):
                case Err(error):
                    return undecoded(context, check=knip_run.check, error=error)
                case text:
                    found = tool_output.knip(
                        decoded_knip(text.value), status=status
                    )
    match found:
        case Err(error):
            return undecoded(context, check=knip_run.check, error=error)
        case _:
            return found.value


KNIP_AUDITS: Final = FrozenOrderedDict[str, tuple[KnipMode, FrozenList[str]]]((
    ("knip-audit.json", ("production", FrozenList(("--production",)))),
    ("knip-tests-audit.json", ("tests", FrozenList())),
))


def knip_audited(knip_run: KnipRun) -> Outcome | Verdict:
    context = knip_run.context
    match globs := audit_globs(context, check=knip_run.check, family=UNUSED):
        case Err(error):
            return error
        case _:
            if not globs.value:
                return Outcome()
    logs = context.logs
    for name, (mode, flags) in KNIP_AUDITS.items():
        status = knip_ran(
            knip_run,
            report=logs / name,
            mode=mode,
            flags=(*flags, "--no-exit-code"),
            purpose=ConfigPurpose.AUDIT,
        )
        match status:
            case Verdict():
                return status
            case _:
                pass
    root = context.project

    @std.result.do
    def audit_reports() -> Generator[Err[Malformed, object], None, Outcome]:
        reports = yield from collected(
            read_or_empty(root, path=logs / name) for name in KNIP_AUDITS
        )
        exceptions = yield from exceptions_at(root)
        outcome = yield from staleness.knip(
            FrozenList(decoded_knip(report) for report in reports),
            exceptions=exceptions,
        )
        return outcome

    return applied(
        context,
        check=knip_run.check,
        result=audit_reports(),
    )


def unused(context: Context) -> Verdict:
    match tools := prepared_tools(context, check="unused"):
        case Verdict():
            return tools
        case _:
            found = knip_reported(
                KnipRun(context=context, tools=tools, check="unused"),
                name="knip",
                mode="production",
                flags=("--production",),
            )
    return combined(context, check="unused", parts=FrozenList((found,)))


def unused_tests(context: Context) -> Verdict:
    match tools := prepared_tools(context, check="unused-tests"):
        case Verdict():
            return tools
        case _:
            run = KnipRun(context=context, tools=tools, check="unused-tests")
    found = knip_reported(run, name="knip-tests", mode="tests", flags=())
    match found:
        case Verdict():
            return found
        case _:
            hints = context.logs / f"knip-tests{HINTS_SUFFIX}"
    root = context.project

    @std.result.do
    def stale_test_hints() -> Generator[Err[Malformed, object], None, Outcome]:
        text = yield from read_or_empty(root, path=hints)
        exceptions = yield from exceptions_at(root)
        outcome = yield from knip.stale(
            Json(list[KnipHint]).parse(text),
            exceptions=exceptions,
        )
        return outcome

    return combined(
        context,
        check="unused-tests",
        parts=FrozenList((
            found,
            applied(
                context,
                check="unused-tests",
                result=stale_test_hints(),
            ),
            knip_audited(run),
        )),
    )


def root(context: Context) -> Path:
    project: Path = context.project
    return project.resolve()


def fast_check_manifests(context: Context) -> Iterator[PurePosixPath]:
    match taken := context.snapshot:
        case Err():
            return
        case _:
            declared = manifests(context, listing=project_listing(taken.value))
    match declared:
        case Err():
            return
        case _:
            yield from (
                path
                for path, manifest in declared.value.items()
                if isinstance(manifest, Ok)
                and (
                    "fast-check" in manifest.value.dev_dependencies
                    or "fast-check" in manifest.value.dependencies
                )
            )


def fast_check_setups(
    context: Context,
    *,
    participants: Iterable[PurePosixPath],
) -> Iterator[str]:
    project: Path = context.project
    standard: Path = standard_folder(context)
    name = "vitest.fast-check.setup.ts"
    source = (standard / name).read_bytes()
    for manifest in participants:
        workspace = (project / manifest).parent
        cache = workspace / knip.CACHE
        cache.mkdir(parents=True, exist_ok=True)
        setup = cache / name
        _ = setup.write_bytes(source)
        yield setup.absolute().as_posix()


def project_vitest(context: Context) -> str:
    folder: Path = context.project
    return next(
        (name for name in VITEST_CONFIGS if (folder / name).is_file()), ""
    )


def standard_vitest(context: Context) -> str:
    folder: Path = context.project
    kept = project_vitest(context)
    participants = FrozenList(fast_check_manifests(context))
    if kept and not participants:
        return ""
    cache = folder / knip.CACHE
    cache.mkdir(parents=True, exist_ok=True)
    standard: Path = standard_folder(context)
    for name in () if kept else VITEST_FILES:
        source = standard / name
        _ = (cache / name).write_bytes(source.read_bytes())
    if not participants:
        return VITEST_CONFIG
    setups = FrozenList(fast_check_setups(context, participants=participants))
    projects = "vitest.fast-check.projects.ts"
    _ = (cache / projects).write_bytes((standard / projects).read_bytes())
    configured = (folder / (kept or VITEST_CONFIG)).resolve()
    wrapper = render(
        typescript_template("vitest-profile.ts"),
        slots=FrozenOrderedDict.of({
            "CONFIG": dumps(configured.as_posix()),
            "PROJECTS": dumps(projects),
            "SETUPS": dumps(setups),
        }),
    )
    _ = (folder / VITEST_PROFILE).write_text(wrapper, encoding="utf-8")
    return VITEST_PROFILE


def vitested(context: Context, *, check: str) -> Verdict:
    if not (context.project / VITEST).exists():
        return NO_VITEST
    match result := catching(OSError)(standard_vitest)(context):
        case Err(error):
            return Verdict(status=Failed(reason=Reason(text=str(error))))
        case _:
            config = result.value
    report: Path = context.logs / f"{check}.json"
    report.unlink(missing_ok=True)
    status = appended(
        context,
        argv=(
            *node_commands.vitest_argv(config, report=report.as_posix()),
            f"--maxWorkers={context.jobs}",
        ),
        log=log_of(context, name=check),
    )
    if status == NOT_STARTED:
        return NO_NODE
    match readable(context.project, path=report):
        case Err(error):
            return undecoded(context, check=check, error=error)
        case text:
            found = vitest_verdict(
                text.value, root=root(context), status=status
            )
    match found:
        case Err(error):
            return undecoded(context, check=check, error=error)
        case _:
            return found.value


def exploration(
    context: Context,
    /,
    *,
    targets: OrderedSequence[str],
) -> Command | None:
    if not (context.project / VITEST).exists():
        return None
    config = standard_vitest(context)
    if config != VITEST_PROFILE:
        return None
    return Command(
        argv=FrozenList((
            *node_commands.NPX,
            "vitest",
            "run",
            f"--config={config}",
            "--mode",
            "explore",
            "--reporter=verbose",
            *targets,
        )),
        cwd=context.project.as_posix(),
    )


def layer_maps_at(
    root: Path,
    *,
    paths: Iterable[PurePath],
) -> Result[
    OrderedMapping[PurePath, Result[FrozenList[Mapped], Malformed]], Malformed
]:
    def decoded(
        found: OrderedMapping[PurePath, str],
    ) -> OrderedMapping[PurePath, Result[FrozenList[Mapped], Malformed]]:
        return FrozenOrderedDict(
            (path, Json(FrozenList[Mapped]).parse(text))
            for path, text in found.items()
        )

    match readable_texts(root, paths=paths):
        case std.result.Ok(texts):
            return Ok(decoded(texts))
        case failure:
            return std.result.Err(failure.error)


def stryker_configured(
    context: Context,
    *,
    setup: StrykerSetup,
    report: str,
) -> str | Verdict:
    judge = partial(
        stryker_config, setup, report=report, templates=stryker_templates()
    )
    match found := accepted(
        context,
        check="mutation",
        judge=judge,
    ):
        case Verdict():
            return found
        case _:
            (written,) = found.lines
    return written


@failing(Verdict)
def stryker_ran(
    context: Context,
    *,
    log: Path,
    setup: StrykerSetup,
    report: Path,
) -> int | Verdict:
    report.unlink(missing_ok=True)
    match config := stryker_configured(
        context, setup=setup, report=report.as_posix()
    ):
        case Verdict():
            return config
        case _:
            status = appended(
                context,
                argv=(
                    *node_commands.stryker_argv(config),
                    "--concurrency",
                    str(context.jobs),
                ),
                log=log,
            )
    return NO_NODE if status == NOT_STARTED else status


def project_stryker(context: Context) -> PurePath:
    project: Path = context.project
    return next(
        (path for path in STRYKER_CONFIGS if (project / path).exists()),
        standard_folder(context) / "stryker.config.json",
    )


@std.result.do
def stryker_setup(
    context: Context,
    *,
    layers: Path,
    definitions: OrderedSequence[Definition],
) -> Generator[Err[Malformed, object], None, StrykerSetup]:
    def unreadable(error: OSError) -> Malformed:
        return Malformed(message=str(error))

    vitest = yield from catching(OSError)(standard_vitest)(context).failing_as(
        unreadable
    )
    maps = yield from layer_maps_at(context.project, paths=(layers,))
    return StrykerSetup(
        config=project_stryker(context),
        vitest=vitest,
        profiled_vitest=(
            project_vitest(context) or VITEST_CONFIG
            if vitest == VITEST_PROFILE
            else ""
        ),
        cwd=context.project.as_posix(),
        layer_maps=FrozenOrderedDict.of(maps),
        mutate=FrozenList(mutation.mutated_ranges(definitions)),
    )


@std.result.do
def mutation_run(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
) -> Generator[Err[Verdict, object], None, Verdict]:
    if not definitions:
        return Verdict(status=Passed())
    stryker: Path = context.project / STRYKER_CORE
    if not stryker.exists():
        return NO_STRYKER
    match layers := layer_map(
        context, check="mutation", scripts=script_paths(context)
    ):
        case Verdict():
            return layers
        case _:
            pass
    match result := stryker_setup(
        context, layers=layers, definitions=definitions
    ):
        case Err(error):
            return undecoded(context, check="mutation", error=error)
        case _:
            setup = result.value
    report = context.logs / "stryker.json"
    ran = yield from stryker_ran(
        context,
        log=log_of(context, name="mutation"),
        setup=setup,
        report=report,
    )
    status = yield from mutants_run(ran, report=report)
    mutants = stryker_mutants(context, report=report, definitions=definitions)
    match mutants:
        case Verdict():
            return mutants
        case _:
            verdict = told(
                context,
                check="mutation",
                outcome=mutation.scored(mutants, status=status),
            )
    return replace(
        verdict,
        unrun=FrozenOrderedDict(
            (
                each.definition.scope,
                Reason(text="Stryker left mutants without a completed result"),
            )
            for each in mutants
            if each.measurement == "incomplete"
        ),
    )


@failing(Verdict)
def mutants_run(status: int, *, report: Path) -> int | Verdict:
    if status > 1 or (status == 1 and not report.is_file()):
        return FAILED
    return status


def stryker_mutants(
    context: Context,
    *,
    report: Path,
    definitions: OrderedSequence[Definition],
) -> OrderedSequence[mutation.FunctionMutants] | Verdict:
    if not report.is_file():
        return mutation.untested(definitions)
    match read_or_empty(context.project, path=report):
        case Err(error):
            return undecoded(context, check="mutation", error=error)
        case text:
            checked = Json(StrykerReport).parse(text.value)
    match checked:
        case Err(error):
            return undecoded(context, check="mutation", error=error)
        case _:
            return mutation.function_mutants(
                stryker_files(checked.value),
                root=root(context),
                definitions=definitions,
            )


def mutated(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
) -> Effect[Verdict]:
    return offload(
        partial(mutation_run, context, definitions=definitions)
    ).merged()


@std.result.do
def mutate_globs(
    context: Context,
    *,
    config: PurePath,
) -> Generator[Err[Malformed, object], None, FrozenList[str]]:
    text = yield from readable(context.project, path=config)
    found = yield from stryker_config_of(
        payloads.decode_stryker(text) if text is not None else None,
        path=config,
    )
    return found.mutate


@std.result.do
def mutable(
    context: Context,
) -> std.result.Steps[FrozenList[PurePosixPath], Malformed]:
    kept = project_stryker(context)
    standard = standard_folder(context) / "stryker.config.json"
    globs = (
        (yield from mutate_globs(context, config=kept))
        if kept.suffix == ".json"
        else FrozenList[str]()
    )
    selected = globs or (yield from mutate_globs(context, config=standard))
    scripts = script_paths(context)
    return FrozenList(mutation.mutable(scripts, globs=selected))


def mutation_units(sources: Iterable[PurePosixPath]) -> Units:
    return Units(
        grain=PerMutant(
            by="test",
            files=Matching(wanted=partial(contains, FrozenOrderedSet(sources))),
            kinds=DEFINITIONS,
        ),
        config=FrozenList((COMPILED, MANIFESTED, *FAST_CHECK_KEYS, *LAYERS)),
        tool="stryker",
    )


def mutation_checks(context: Context) -> FrozenList[Check]:
    match found := mutable(context):
        case Err(error):
            failed = Verdict(status=Failed(reason=Reason(text=error.message)))
            return FrozenList((
                Check(
                    name="mutation", run=failed, checkers=checkers_of(mutated)
                ),
            ))
        case _:
            sources = found.value
    if not sources:
        return FrozenList((
            Check(
                name="mutation",
                run=NO_SCRIPTS,
                checkers=checkers_of(mutated),
            ),
        ))
    manifest_path: Path = context.project / MANIFEST
    return FrozenList((
        Check(
            name="mutation",
            run=PerDefinition(run=mutated)
            if manifest_path.is_file()
            else NO_MANIFEST,
            checkers=checkers_of(mutated),
            units=mutation_units(sources),
            tools=STRYKER_TOOLS,
            options=CheckOptions(
                jobs=JobAllocation.SHARED,
                timing=Timing.REPORT,
                toolchain=Toolchain.PINNED,
            ),
        ),
    ))


def toolchain(context: Context) -> str:
    return f"v{context.pins.NODE}"


def workspace_packages(context: Context) -> FrozenList[str]:
    match found := formatting(context):
        case Err():
            return FrozenList()
        case _:
            return found.value.scopes


TYPES: Final = Check(
    name="types",
    run=Whole(run=defer(typed)),
    checkers=checkers_of(typed),
    units=TYPES_UNITS,
    tools=FrozenList(("TYPESCRIPT", "EFFECT_TSGO")),
    options=CheckOptions(toolchain=Toolchain.PINNED),
)
PACKAGE_CHECKS: Final = FrozenList((
    Check(
        name="unused",
        run=Whole(run=defer(unused)),
        checkers=checkers_of(unused),
        units=UNUSED_UNITS,
        tools=KNIP_TOOLS,
        side="sources",
        options=CheckOptions(toolchain=Toolchain.PINNED),
    ),
    Check(
        name="unused-tests",
        run=Whole(run=defer(unused_tests)),
        checkers=checkers_of(unused_tests),
        units=UNUSED_UNITS,
        tools=KNIP_TOOLS,
        options=CheckOptions(toolchain=Toolchain.PINNED),
    ),
    Check(
        name="test",
        run=Whole(run=partial(defer(vitested), check="test")),
        checkers=checkers_of(vitested),
        units=Units(
            grain=PerTest(),
            config=FAST_CHECK_KEYS,
            tool="vitest",
        ),
        tools=VITEST_TOOLS,
        options=CheckOptions(
            toolchain=Toolchain.PINNED, jobs=JobAllocation.SHARED
        ),
        side="tests",
    ),
))


WEB_TEMPLATES: Final = "fixtures/web-templates"
OXLINT_TEMPLATES: Final = (
    f"{WEB_TEMPLATES}/oxlint-active.ts",
    f"{WEB_TEMPLATES}/oxlint-imports.ts",
    f"{WEB_TEMPLATES}/oxlint-inspection.ts",
    f"{WEB_TEMPLATES}/oxlint-layer.ts",
)
VITEST_TEMPLATES: Final = (f"{WEB_TEMPLATES}/vitest-profile.ts",)
STRYKER_TEMPLATES: Final = (
    f"{WEB_TEMPLATES}/stryker-import.ts",
    f"{WEB_TEMPLATES}/stryker-json-import.ts",
    f"{WEB_TEMPLATES}/stryker-profile.ts",
    f"{WEB_TEMPLATES}/stryker.ts",
)


SHIPPED: Final = FrozenOrderedDict.of({
    "format": ("tools", OXFMT_CONFIG),
    "exceptions": OXLINT_TEMPLATES,
    "lint": ("tools", OXLINT, SHELL, *OXLINT_TEMPLATES),
    "types": ("tools", "tsconfig.base.json"),
    "unused": ("tools", KNIP_HINTS),
    "unused-tests": ("tools", KNIP_HINTS),
    "test": (
        "tools",
        "vitest.config.ts",
        "vitest.fast-check.projects.ts",
        "vitest.fast-check.setup.ts",
        "vitest.setup.ts",
        *VITEST_TEMPLATES,
    ),
    "mutation": (
        "tools",
        "stryker.config.json",
        SHELL,
        "vitest.config.ts",
        "vitest.fast-check.projects.ts",
        "vitest.fast-check.setup.ts",
        "vitest.setup.ts",
        *VITEST_TEMPLATES,
        *STRYKER_TEMPLATES,
    ),
})


OWN_CONFIGS: Final = FrozenOrderedDict.of({
    "format": format_scopes.CONFIGS,
    "lint": (OXLINT,),
    "unused": knip.CONFIGS,
    "unused-tests": knip.CONFIGS,
    "test": VITEST_CONFIGS,
    "mutation": (*STRYKER_CONFIGS, *VITEST_CONFIGS),
})


def shipped(check: Check, *, context: Context) -> Check:
    standard = standard_folder(context)
    return replace(
        check,
        shipped=FrozenList((
            *check.shipped,
            *(
                (standard / name).as_posix()
                for name in SHIPPED.get(check.name, ())
            ),
            *(
                (context.project / name).as_posix()
                for name in OWN_CONFIGS.get(check.name, ())
            ),
        )),
    )


def checks(context: Context) -> FrozenList[Check]:
    config = project_vitest(context)
    setup = vitest_setup.files(context.project, config=config)
    scan = partial(defer(vitest_setup.checked), setup=setup, scans=rule_scans)
    declarations = repository_checks(
        context,
        policy=excepted,
        scan=scan,
        shipped=policies.shipped_standards(
            STANDARD_POLICY.configuration, standards=context.standards
        ),
    )
    return FrozenList((
        *(
            shipped(declaration, context=context)
            if declaration.name == "exceptions"
            else declaration
            for declaration in vitest_setup.keyed(
                declarations, project=context.project, config=config
            )
        ),
        *(
            shipped(
                vitest_setup.supported(check, config=config, setup=setup),
                context=context,
            )
            for check in tool_checks(context)
        ),
        metrics.duplication(context, formats="typescript,javascript,css"),
        metrics.volume("ts,tsx,js,mjs,jsx,css"),
    ))


def tool_checks(context: Context) -> FrozenList[Check]:
    compiler: Path = context.project / COMPILER
    manifest_path: Path = context.project / MANIFEST
    return FrozenList((
        format_check(context),
        Check(
            name="lint",
            run=Whole(run=linted),
            checkers=checkers_of(linted),
            units=LINT,
            tools=LINT_TOOLS,
            options=CheckOptions(toolchain=Toolchain.PINNED),
        ),
        *((TYPES,) if compiler.is_file() else ()),
        *(PACKAGE_CHECKS if manifest_path.is_file() else ()),
        *mutation_checks(context),
    ))


def taught(_standards: str) -> Teaching:
    return Teaching(
        configs=FrozenList(((HOME / RULES_FOLDER / SGCONFIG).as_posix(),)),
        guided=FrozenOrderedDict.of({
            **layering.GUIDANCE,
            **knip.GUIDANCE,
            RuleId("lint/standards-test/nondeterministic-input"): Guided(
                note=(
                    "pass fixed IDs and controlled clocks to tests and draw"
                    " varying inputs through property strategies"
                ),
                topic=Topic.TESTS,
            ),
            RuleId("lint/standards-test/property-profile"): Guided(
                note=(
                    "install `fast-check@4.11.0` as a dev dependency in the"
                    " participating project or workspace, use the shared seed"
                    " and run count, and commit regression cases with `examples`."
                    " Give core types their own arbitrary and test the shell"
                    " with examples at its seam."
                ),
                topic=Topic.TESTS,
            ),
        }),
    )


LANGUAGE: Final = Package(
    language="typescript",
    files=TYPESCRIPT_CODE,
    tools=tools,
    checks=defer(checks),
    toolchain=toolchain,
    packages=workspace_packages,
    unready=unlocked,
    teaching=taught,
    explore=exploration,
    formatter=Formatter(
        pin="OXFMT",
        configs=FrozenList(format_scopes.CONFIGS),
        format=formatted_text,
    ),
)
