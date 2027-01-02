from collections.abc import Iterable, Iterator
from enum import Enum, auto
from functools import partial
from glob import escape
from hashlib import sha256
from importlib.resources import files
from itertools import compress
from os import pathsep
from pathlib import Path, PurePosixPath
from posixpath import relpath
from sys import stdlib_module_names
from typing import Final, Never, assert_never

import std.effect
import std.files
import std.result
from checks.base import ast_grep
from checks.base.git_index import project_entries
from checks.base.mutation import MutationPlan
from checks.base.values import (
    Failed,
    Finding,
    Outcome,
    Passed,
    Reason,
    Skipped,
    Verdict,
    summarized,
)
from checks.languages import (
    metrics,
    policies,
    scanning,
)
from checks.languages.judging import (
    checkers_of,
    end_to_end_at,
    exceptions_at,
    exceptions_read,
    readable,
    readable_texts,
    ruled,
    text_of,
    text_read,
    texts_read,
    told,
    undecoded,
)
from checks.languages.repository import repository_checks
from checks.languages.tools import NO_UVX, into, logged_text, piped
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Command,
    JobAllocation,
    Launches,
    MergedStreams,
    PerDefinition,
    Rule,
    Toolchain,
    Tools,
    Whole,
    Workspace,
)
from checks.plan.end_to_end import STARTS_OWN_PROGRAM, started
from checks.plan.package import Package
from checks.plan.skills import Formatter, Teaching
from checks.plan.units import PerRule, Units, nearest
from checks.plan.verdicts import FAILED, NOT_STARTED, exited, stopped
from checks.rules.repository.drift import Configuration
from checks.runtime import schemas
from checks.runtime.markup import decode_xml
from checks.runtime.process import appended, kept, removed
from checks.runtime.runner import log_of
from checks.runtime.temp import TMPDIR
from librarian.shell.python_symbols import MissingTypeStubsError
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, Scope, collected
from std.files import allocate_directory
from std.record import amend, record, stateful, to
from std.result import Err, Ok, Result, Steps, do
from std.schema import Malformed
from std.stream import each, step
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.git_index import Entry, Snapshot
lazy from checks.base.modules import ModuleName
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.sides import Side
lazy from checks.plan.declaration import Context, Definition
lazy from checks.plan.tools import Tool
lazy from checks.plan.units import RuleFiles
lazy from checks.runtime.schemas import Decoders

from standards_python.languages import profiles, units, unused, vendor_fixes
from standards_python.languages.coverage_context import (
    HYPOTHESIS_PLUGIN,
    TEST_PLUGINS,
    coverage_context_stamp,
)
from standards_python.languages.failure_overlap_checker import analyze_overlays
from standards_python.languages.files import (
    canonical,
    read_regular,
    read_sources,
    regular,
    write_changes,
)
from standards_python.languages.hermetic import (
    HYPOTHESIS,
    NO_ENVIRONMENT,
    PythonTree,
    failed_start,
    opened,
    tool_pins,
)
from standards_python.languages.mutation_fates import (
    FILTERS,
    KILLERS,
    KILLERS_DIR,
    MUTATION_WORKSPACE,
    MUTMUT_VERSION,
    PREPARE,
    CoverageMembership,
    CoverageProvider,
    MembershipStatus,
    MutationDecodeFailure,
    MutationWork,
    execution_stamp,
    filtered_sources,
    measured_scopes,
    module_metadata,
    mutation_work,
    observed,
    reused,
    scanned_sources,
)
from standards_python.languages.mutmut_coverage import (
    coverage_discovery,
    effective_coverage,
    mutation_coverage,
    recorded_membership,
)
from standards_python.languages.mutmut_recording import (
    recorded_coverage,
    recording_run,
)
from standards_python.languages.payloads import decode_pyproject
from standards_python.languages.ruff_policy import (
    ApiPolicy,
    Probe,
    scoped_findings,
)
from standards_python.languages.sourced import (
    PYPROJECT,
    SourceJudge,
    available,
    checked,
    cli_main_judged,
    indexed,
    judge_sources,
    project_index,
    project_role,
    pyproject_at,
    pyproject_loaded,
    pyproject_read,
    sourced,
    used_by_read,
)
from standards_python.languages.tool_reports import (
    ruff_scanned,
    ruff_violations,
    type_findings,
)
from standards_python.languages.workspace import (
    dependencies,
    lock_of,
    member_manifests,
    pure,
    sourced_pyproject,
)
from standards_python.rules import (
    banned,
    bool_rules,
    chained_get,
    cli_main,
    codec_inputs,
    collection_calls,
    collection_pipeline,
    collection_returns,
    command_pipeline,
    deterministic_tests,
    direct_io,
    enum_rules,
    external_records,
    failure_overlap,
    failure_probes,
    hook_bases,
    host_paths,
    immutability,
    iterator_input,
    metadata_calls,
    metric_exports,
    module_sentinels,
    nested_calls,
    parameters,
    policy,
    private_imports,
    purity,
    pyproject,
    record_defaults,
    record_fields,
    record_input,
    record_order,
    record_variants,
    report_records,
    report_tables,
    retired_commands,
    retry_loops,
    runtime_entry,
    runtime_inputs,
    runtime_mechanisms,
    shared_cpus,
    shell_architecture,
    single_argument,
    specialise,
    std_api,
    step_composition,
    string_dispatch,
    structure,
    structured_fields,
    suite_boundaries,
    symbol_rules,
    thread_dispatch,
    toml_schemas,
    utf8_json,
    validation,
    vendor_calls,
    vulture,
    web_literals,
)
from standards_python.rules.banned import RuleScope
from standards_python.rules.catalog import (
    CLI_MAIN,
    DETERMINISTIC_TEST_RULE_IDS,
    FAILURE_OVERLAP,
    GUARDED_VENDOR_CALLS,
    IMPORT_THE_NAME,
    NO_COLLECTIONS_MODULE,
    PYTHON_CODE,
    THREAD_DISPATCH,
)
from standards_python.rules.collection_returns import (
    without_duplicate_loop_findings,
)
from standards_python.rules.commands import (
    MUTMUT_RUNNER,
    RELEASE,
    UV_RUN,
    ImportEnvironment,
    import_linter,
    mutmut_run,
)
from standards_python.rules.dependencies import (
    called_side,
    dependent_use,
    folder_of,
    manifest_folders,
    own_callers,
    python_entries,
)
from standards_python.rules.drift import (
    PYTHON,
    PYTHON_STANDARD,
    RULES_CONFIG,
    RULES_CORE_CONFIG,
    import_matches,
    python_drift,
    python_wanted,
)
from standards_python.rules.items import sources_items
from standards_python.rules.module_reach import package_of
from standards_python.rules.mutmut import (
    FunctionScore,
    MutmutRun,
    function_findings,
    judge_mutmut,
    mutant_patterns,
    mutmut_outcome,
    passing_functions,
)
from standards_python.rules.pyproject import Pyproject, shell_containers
from standards_python.rules.tool_config import (
    RUFF_EXCLUDED,
    RuffRun,
    basedpyright_config,
    ruff_config,
    ruff_stale,
)
from standards_python.rules.tool_output import (
    case_durations,
    failures,
    lint_outcome,
    reported,
    ruff_finding,
    test_file,
    uncollected_ids,
)
from standards_python.rules.vulture import pairs_tests
lazy from standards_python.languages.failure_overlap_checker import ProbeResults
lazy from standards_python.rules.dependencies import Use
lazy from standards_python.rules.outside_users import UsedBy
lazy from standards_python.rules.pyproject import ProjectRole

DECODERS: Final[Decoders] = schemas.DECODERS | FrozenOrderedDict(
    schemas.declared(pyproject.PYPROJECT, decode=decode_pyproject)
)
PACKAGE: Final = files("standards_python")
HOME: Final = Path(str(PACKAGE))
STANDARD_POLICY: Final = policies.Standard(
    configuration=amend(PYTHON, to(Configuration, home=HOME.as_posix())),
    drift=python_drift,
    wanted=python_wanted,
    parse=policy.parse,
    findings=policy.findings,
    suppressions=policy.suppressions,
    decoders=DECODERS,
)


CONTRACTS: Final = ".importlinter"
USAGE_ERROR: Final = 4
NO_LOCK: Final = Verdict(status=Skipped(reason=Reason(text="no uv.lock")))
NO_UV: Final = Verdict(
    status=Skipped(reason=Reason(text="uv not installed", fix="install uv")),
)
NO_FORK: Final = Verdict(
    status=Skipped(
        reason=Reason(
            text="mutmut needs os.fork",
            fix="run it on Linux, macOS or WSL",
        ),
    ),
)
FORK: Final = "import os; os.fork"
ENVIRONMENT: Final = "import sys; print(sys.executable)"
RECORDER: Final = "librarian.shell.interfaces.recorder"
FINDS_RECORDER: Final = (
    "import importlib.util, sys;"
    f" sys.exit(importlib.util.find_spec({RECORDER!r}) is None)"
)
NOTHING_MATCHES: Final = b"Filtered for specific mutants, but nothing matches"
MUTANTS_RUN: Final = PurePosixPath("mutants/checks-run")
MUTANT_INPUTS: Final = PurePosixPath("mutants/checks-generation-inputs")


@record
class Sides:
    sources: FrozenList[PurePosixPath]
    tests: FrozenList[PurePosixPath]

    def files(self) -> FrozenList[PurePosixPath]:
        return FrozenList.of(
            sorted((*self.sources, *self.tests), key=PurePosixPath.as_posix)
        )

    def has(self, side: Side | None) -> bool:
        return side is None or bool(
            self.tests if side == "tests" else self.sources,
        )


def sides_of(context: Context) -> Sides:
    found = FrozenList.of(
        (side, entry.path)
        for entry in project_entries(context.snapshot)
        if (side := PYTHON_CODE.side(entry.path))
    )
    return Sides(
        sources=FrozenList.of(
            path for side, path in found if side == "sources"
        ),
        tests=FrozenList.of(path for side, path in found if side == "tests"),
    )


def configured(context: Context, *, section: str) -> bool:
    return any(
        line.startswith(section)
        for line in logged_text(context.project / PYPROJECT).splitlines()
    )


def locked(context: Context) -> Effect[bool]:
    return lock_of(context) >> regular


STANDARD: Final = HOME / PYTHON_STANDARD


def ruff_of(context: Context) -> FrozenList[str]:
    return FrozenList("uvx", "-q", f"ruff@{context.pins.RUFF}")


class RuffExceptions(Enum):
    PROJECT = auto()
    DEFAULTS = auto()


@std.result.do
def config_line(
    context: Context,
    *,
    shell: Iterable[PurePosixPath] = (),
    exceptions: RuffExceptions = RuffExceptions.PROJECT,
) -> std.result.Steps[str, Malformed]:
    def configured_line(declared: Exceptions) -> str:
        entries = (
            declared.entries if exceptions is RuffExceptions.PROJECT else ()
        )
        return ruff_config(entries, shell=shell)

    declared = yield from exceptions_at(context.project)
    return configured_line(declared)


def standard_unless(context: Context, *, section: str) -> FrozenList[str]:
    if configured(context, section=section):
        return FrozenList()
    return FrozenList(STANDARD.as_posix())


def ruff_standalone(context: Context) -> bool:
    return any(
        readable(context.project, path=PurePosixPath(name)) != Ok(None)
        for name in units.RUFF_FILES
    )


def ruff_shipped(context: Context) -> FrozenList[str]:
    if ruff_standalone(context):
        return FrozenList()
    return standard_unless(context, section="[tool.ruff")


def ruff_base(context: Context) -> FrozenList[str]:
    if ruff_standalone(context):
        return FrozenList("--preview")
    shipped = standard_unless(context, section="[tool.ruff")
    return FrozenList("--config", *shipped) if shipped else FrozenList()


def ruff(
    context: Context,
    *,
    command: str,
    config: str,
    flags: Iterable[str],
) -> FrozenList[str]:
    return FrozenList(
        *ruff_of(context),
        command,
        *ruff_base(context),
        "--config",
        RUFF_EXCLUDED,
        "--config",
        config,
        *flags,
        ".",
    )


def executed(
    context: Context,
    *,
    check: str,
    argv: Iterable[str],
) -> Effect[int]:
    return appended(context, argv=argv, log=log_of(context, name=check))


class Formatting(Enum):
    CHECK = auto()
    FIX = auto()


def parameter_sources(context: Context) -> Iterator[PurePosixPath]:
    return (
        entry.path
        for entry in project_entries(context.snapshot)
        if entry.mode.startswith("100") and PYTHON_CODE.holds(entry.path)
    )


@std.effect.do
def parameter_edits(
    context: Context,
) -> std.effect.Steps[Verdict | None, Malformed]:
    texts = yield from read_sources(
        context.project, files=parameter_sources(context)
    )
    changes = FrozenOrderedDict.of_pairs(
        (path, patched)
        for path, source in texts.items()
        if (patched := parameters.corrected(source)) != source
    )
    if not changes:
        return None
    _ = yield from write_changes(
        context.project, originals=texts, changes=changes
    )
    return Verdict(status=Passed())


@blocking.step
@do
def format_arguments(
    context: Context,
    *,
    mode: Formatting,
) -> Steps[FrozenList[str], Malformed]:
    excepted = yield from config_line(context)
    return ruff(
        context,
        command="format",
        config=excepted,
        flags=("--output-format=json", "--check")
        if mode is Formatting.CHECK
        else (),
    )


@std.effect.do
def format_checked(
    context: Context,
) -> std.effect.Steps[Verdict, Malformed]:
    argv = yield from (context >> format_arguments(mode=Formatting.CHECK))
    texts = yield from read_sources(
        context.project, files=parameter_sources(context)
    )
    status = yield from into(
        context, check="format", name="ruff-format.json", argv=argv
    )
    if status == NOT_STARTED:
        return NO_UVX
    report = yield from (context >> tool_output(name="ruff-format.json"))
    if status and not report:
        return FAILED
    unformatted = yield from ruff_violations(report, root=context.project)
    found = FrozenList(
        *parameters.findings(texts), *map(ruff_finding, unformatted)
    )
    outcome = reported(found, status=1 if found else status)
    verdict = yield from (context >> told(check="format", outcome=outcome))
    return verdict


@std.effect.do
def format_fixed(
    context: Context,
) -> std.effect.Steps[Verdict, Malformed]:
    argv = yield from (context >> format_arguments(mode=Formatting.FIX))
    _ = yield from parameter_edits(context)
    invoke = executed(context, check="format", argv=argv)
    status = yield from invoke
    if status:
        return exited(status, missing=NO_UVX)
    match (yield from parameter_edits(context)):
        case None:
            return Verdict(status=Passed())
        case _:
            return exited((yield from invoke), missing=NO_UVX)


@std.effect.do
def formatted(
    context: Context,
    *,
    mode: Formatting,
) -> std.effect.Steps[Verdict, Never]:
    steps = (
        format_checked(context)
        if mode is Formatting.CHECK
        else format_fixed(context)
    )
    match (yield from steps.merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="format", error=error)
            )
            return failure
        case verdict:
            return verdict


def formatted_text(
    context: Context,
    /,
    *,
    path: PurePosixPath,
    text: str,
) -> Effect[str, Malformed]:
    return piped(
        context,
        argv=(
            *ruff_of(context),
            "format",
            *ruff_base(context),
            "--config",
            RUFF_EXCLUDED,
            "--stdin-filename",
            path.as_posix(),
            "-",
        ),
        text=text,
    )


@blocking.step
def tool_output(context: Context, *, name: str) -> Result[str, Malformed]:
    match readable(context.logs, path=PurePosixPath(name)):
        case Err(error):
            return Err(error)
        case Ok(str() as text):
            return Ok(text)
        case _:
            return Err(Malformed(message=f"missing tool output {name}"))


@std.effect.do
def stale_ruff(
    context: Context,
    *,
    defaults: str,
    sources: OrderedSequence[PurePosixPath],
    policy: ApiPolicy,
) -> std.effect.Steps[Outcome | Verdict, Never]:
    files = yield from into(
        context,
        check="lint",
        name="ruff-files",
        argv=ruff(
            context,
            command="check",
            config=defaults,
            flags=("--show-files",),
        ),
    )
    if files:
        return FAILED
    status = yield from into(
        context,
        check="lint",
        name="ruff-findings.json",
        argv=ruff(
            context,
            command="check",
            config=defaults,
            flags=("--output-format=json",),
        ),
    )
    if status > 1:
        return FAILED
    match (
        yield from stale_ruff_judged(
            context, sources=sources, policy=policy
        ).merged()
    ):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="lint", error=error)
            )
            return failure
        case outcome:
            return outcome


@std.effect.do
def stale_ruff_judged(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
    policy: ApiPolicy,
) -> std.effect.Steps[Outcome, Malformed]:
    report = yield from ruff_violations(
        (yield from (context >> tool_output(name="ruff-findings.json"))),
        root=context.project,
    )
    scoped = FrozenList.of(
        (
            yield from scoped_findings(
                context, report, policy=policy, probe=Probe.UNEXCEPTED
            )
        )
    )
    owned = yield from ownership_findings(
        context, found=map(ruff_finding, scoped)
    )
    remaining = FrozenOrderedSet.of(owned)
    listing = yield from (context >> tool_output(name="ruff-files"))
    ran = RuffRun(
        scanned=FrozenList.of(ruff_scanned(listing, root=context.project)),
        report=Ok(
            FrozenList.of(
                item for item in scoped if ruff_finding(item) in remaining
            )
        ),
    )
    exceptions = yield from exceptions_at(context.project)
    outcome = yield from ruff_stale(ran, tracked=sources, exceptions=exceptions)
    return outcome


@record
class LintConfigs:
    excepted: str
    defaults: str
    policy: ApiPolicy


@do
def lint_configs(
    context: Context,
    *,
    sources: Iterable[PurePosixPath],
) -> Steps[LintConfigs, Malformed]:
    loaded = yield from pyproject_loaded(context.project)
    role = yield from project_role(context, part=loaded)
    shell = purity.effect_paths(loaded, paths=FrozenList.of(sources))
    excepted = yield from config_line(context, shell=shell)
    defaults = yield from config_line(
        context, shell=shell, exceptions=RuffExceptions.DEFAULTS
    )
    return LintConfigs(
        excepted=excepted,
        defaults=defaults,
        policy=ApiPolicy(
            role=role,
            shell=FrozenOrderedSet.of(shell),
            interfaces=loaded.tools.interfaces,
            provided=available(
                context, role=role, requested=FrozenOrderedSet(std_api.YAML)
            ),
        ),
    )


class ImportOwnership(Enum):
    REPORT = auto()
    ENFORCE = auto()


@do
def ownership_findings(
    context: Context,
    *,
    found: Iterable[Finding],
    ownership: ImportOwnership = ImportOwnership.REPORT,
) -> Steps[FrozenList[Finding], Malformed]:
    paths = FrozenList.of(
        entry.path for entry in project_entries(context.snapshot)
    )
    candidates = FrozenList.of(
        path for path in paths if PYTHON_CODE.holds(path)
    )
    sources = (
        (yield from readable_texts(context.project, paths=candidates))
        if ownership is ImportOwnership.ENFORCE
        else FrozenOrderedDict[PurePosixPath, str]()
    )
    return private_imports.private_imports(
        FrozenList.of(found), paths=paths, sources=sources
    )


@std.effect.do
def lint_report(
    context: Context,
    *,
    status: int,
    policy: ApiPolicy,
) -> std.effect.Steps[Outcome | Verdict, Never]:
    found = lint_findings(context, status=status, policy=policy)
    match (yield from found.merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="lint", error=error)
            )
            return failure
        case outcome:
            return outcome


@std.effect.do
def lint_findings(
    context: Context,
    *,
    status: int,
    policy: ApiPolicy,
) -> std.effect.Steps[Outcome, Malformed]:
    report = yield from (context >> tool_output(name="ruff.json"))
    found = yield from ruff_violations(report, root=context.project)
    scoped = yield from scoped_findings(
        context, found, policy=policy, probe=Probe.ACTIVE
    )
    remaining = yield from ownership_findings(
        context,
        found=map(ruff_finding, scoped),
        ownership=ImportOwnership.ENFORCE,
    )
    cleared = status == 1 and found and not remaining
    return Outcome(
        findings=remaining,
        status=0 if cleared else max(status, 1 if remaining else 0),
    )


@std.effect.do
def lint_judged(
    context: Context,
    *,
    configs: LintConfigs,
    sources: OrderedSequence[PurePosixPath],
    status: int,
) -> std.effect.Steps[Outcome | Verdict, Never]:
    match (
        yield from lint_report(context, status=status, policy=configs.policy)
    ):
        case Verdict() as verdict:
            return verdict
        case found:
            pass
    if configs.defaults == configs.excepted:
        return lint_outcome(
            found.findings, status=found.status, stale=Outcome()
        )
    match (
        yield from stale_ruff(
            context,
            defaults=configs.defaults,
            sources=sources,
            policy=configs.policy,
        )
    ):
        case Verdict() as verdict:
            return verdict
        case stale:
            return lint_outcome(
                found.findings, status=found.status, stale=stale
            )


@std.effect.do
def relinted(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Never]:
    match lint_configs(context, sources=sources):
        case Ok(configs):
            pass
        case failure:
            failure = yield from (
                context >> undecoded(check="lint", error=failure.error)
            )
            return failure
    status = yield from into(
        context,
        check="lint",
        name="ruff.json",
        argv=ruff(
            context,
            command="check",
            config=configs.excepted,
            flags=(
                "--fix",
                *(
                    ("--unfixable", runtime_mechanisms.CLASS_CONFIG)
                    if configs.policy.role == "runtime"
                    else ()
                ),
                "--output-format=json",
            ),
        ),
    )
    if status != 1:
        return exited(status, missing=NO_UVX)
    match (
        yield from lint_report(context, status=status, policy=configs.policy)
    ):
        case Verdict() as verdict:
            return verdict
        case found:
            verdict = yield from (
                context
                >> told(
                    check="lint",
                    outcome=reported(found.findings, status=found.status),
                )
            )
            return verdict


@std.effect.do
def linted(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Never]:
    match lint_configs(context, sources=sources):
        case Ok(configs):
            pass
        case failure:
            failure = yield from (
                context >> undecoded(check="lint", error=failure.error)
            )
            return failure
    excepted = configs.excepted
    status = yield from into(
        context,
        check="lint",
        name="ruff.json",
        argv=ruff(
            context,
            command="check",
            config=excepted,
            flags=("--output-format=json",),
        ),
    )
    stop = stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)
    if stop is not None:
        return stop
    match (
        yield from lint_judged(
            context, configs=configs, sources=sources, status=status
        )
    ):
        case Verdict() as verdict:
            return verdict
        case outcome:
            verdict = yield from (
                context >> told(check="lint", outcome=outcome)
            )
            return verdict


@std.effect.do
def types_config(context: Context) -> std.effect.Steps[Path, Malformed]:
    if configured(context, section="[tool.basedpyright]"):
        return Path(PYPROJECT)
    root = context.project
    pyproject = decode_pyproject(text_of(STANDARD))
    rendered = yield from basedpyright_config(
        STANDARD,
        pyproject=pyproject,
        extra_paths=(root / "src", root),
    )
    yield from kept(
        std.files.File(context.logs / "pyrightconfig.json"),
        text=f"{rendered}\n".encode(),
    )
    return context.logs


def type_report(context: Context) -> Effect[FrozenList[Finding], Malformed]:
    return (
        context
        >> tool_output(name="basedpyright.json")
        >> partial(type_findings, root=context.project)
    )


@std.effect.do
def type_checked(
    context: Context,
    *,
    check: str,
    prefix: str,
    files: OrderedSequence[PurePosixPath],
    interpreter: str | None = None,
) -> std.effect.Steps[int | Verdict, Never]:
    match (yield from types_config(context).merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check=check, error=error)
            )
            return failure
        case config:
            pass
    python = (
        interpreter
        if interpreter is not None
        else (yield from type_interpreter(context, check=check, prefix=prefix))
    )
    match python:
        case Verdict():
            return python
        case str():
            pass
        case _:
            assert_never(python)
    status = yield from into(
        context,
        check=check,
        name=f"{prefix}basedpyright.json",
        argv=(
            "uvx",
            "-q",
            f"basedpyright@{context.pins.BASEDPYRIGHT}",
            "--project",
            config.as_posix(),
            "--pythonpath",
            python,
            "--outputjson",
            *(path.as_posix() for path in files),
        ),
    )
    return NO_UVX if status == NOT_STARTED else status


@std.effect.do
def type_interpreter(
    context: Context,
    *,
    check: str,
    prefix: str,
) -> std.effect.Steps[str | Verdict, Never]:
    environment = f"{prefix}environment"
    probe = yield from into(
        context,
        check=check,
        name=environment,
        argv=("uv", "run", "--frozen", "-q", "python", "-c", ENVIRONMENT),
    )
    if probe == NOT_STARTED:
        return NO_UV
    if probe:
        return FAILED
    match (yield from (context >> tool_output(name=environment)).merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check=check, error=error)
            )
            return failure
        case interpreter:
            return interpreter.strip()


@std.effect.do
def typed(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Never]:
    match (
        yield from type_checked(context, check="types", prefix="", files=files)
    ):
        case Verdict() as verdict:
            return verdict
        case status:
            pass
    match (yield from type_report(context).merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="types", error=error)
            )
            return failure
        case found:
            verdict = yield from (
                context
                >> told(check="types", outcome=reported(found, status=status))
            )
            return verdict


def types(
    context: Context,
    *,
    environment: ImportEnvironment,
    files: OrderedSequence[PurePosixPath],
) -> Check:
    return Check(
        name="types",
        run=Whole(run=partial(typed, files=files))
        if environment is ImportEnvironment.LOCKED
        else NO_LOCK,
        checkers=checkers_of(typed),
        units=units.TYPES,
        tools=FrozenList("BASEDPYRIGHT"),
        options=CheckOptions(toolchain=Toolchain.PINNED),
        launches=Launches.PINNED,
        shipped=standard_unless(context, section="[tool.basedpyright]"),
    )


@std.effect.do
def mapped_report(
    tree: PythonTree,
    report: Path,
) -> std.effect.Steps[bytes | None, OSError]:
    contents = yield from read_regular(report)
    if contents is None:
        return None
    mapped = tree.reported(contents)
    if mapped != contents:
        yield from (mapped >> std.files.File(report))
    return mapped


@step
@std.effect.do
def pytest_report(
    context: Context,
    *,
    check: str,
    contents: bytes | None,
    status: int,
) -> std.effect.Steps[Verdict, Never]:
    if contents is None:
        return Verdict(status=Passed() if status == 0 else Failed())
    match decode_xml(contents.decode(errors="replace")):
        case Ok(decoded):
            return Verdict(
                status=Passed() if status == 0 else Failed(),
                findings=FrozenList.of(
                    failures(context.project, report=decoded)
                )
                if status
                else FrozenList(),
                duration_by_scope=FrozenOrderedDict.of_pairs(
                    case_durations(context.project, report=decoded)
                ),
            )
        case failure:
            rejected = yield from (
                context >> undecoded(check=check, error=failure.error)
            )
            return rejected


@std.effect.do
def recorder(tree: PythonTree) -> std.effect.Steps[int, Never]:
    done = yield from tree.called((tree.python, "-c", FINDS_RECORDER))
    return done.status


@std.effect.do
def basetemp(
    tree: PythonTree,
    *,
    check: str,
) -> std.effect.Steps[FrozenList[str], OSError]:
    match tree.run.environment.get(TMPDIR):
        case None:
            return FrozenList()
        case temp:
            folder = yield from allocate_directory(
                prefix=f"{check}.", inside=Path(temp)
            )
            return FrozenList(f"--basetemp={folder}")


@record
class Unfound:
    failed: Verdict


@std.effect.do
def pytested(
    tree: PythonTree,
    *,
    check: str,
    arguments: Iterable[str],
) -> std.effect.Steps[Verdict | Unfound, OSError, Scope]:
    context = tree.context
    report = context.logs / f"{check}.xml"
    yield from removed_file(report)
    scratch = yield from basetemp(tree, check=check)
    flags = (
        *arguments,
        *scratch,
        f"--junitxml={report.as_posix()}",
        "-o",
        "junit_family=xunit1",
    )
    log = log_of(context, name=check)
    if context.audit_pytest is not None:
        tools = amend(context.tools, to(Tools, run=context.audit_pytest))
        auditing = amend(
            tree,
            to(PythonTree, context=amend(context, to(Context, tools=tools))),
        )
        done = yield from auditing.pytest(flags, log=log)
        status = done.status
    elif (yield from recorder(tree)) == 0:
        status = yield from recording_run(tree, arguments=flags, log=log)
    else:
        done = yield from tree.pytest(flags, log=log)
        status = done.status
    contents = yield from mapped_report(tree, report)
    if status == NOT_STARTED:
        return failed_start()
    verdict = yield from (
        context >> pytest_report(check=check, contents=contents, status=status)
    )
    return Unfound(failed=verdict) if status == USAGE_ERROR else verdict


@std.effect.do
def uncollected(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
) -> std.effect.Steps[FrozenList[str] | Verdict, Never]:
    files = FrozenOrderedSet.of(map(test_file, selected))
    done = yield from tree.pytest((*RELEASE, "--collect-only", *files))
    match done.status:
        case 0 | 5:
            listed = done.stdout.decode(errors="replace")
            return FrozenList.of(uncollected_ids(selected, listed=listed))
        case status if status == NOT_STARTED:
            return failed_start()
        case _:
            return FrozenList()


def pytest_verdict(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
) -> Effect[Verdict | Unfound, OSError, Scope]:
    return pytested(
        tree,
        check="test",
        arguments=RELEASE
        if tree.context.audit_pytest is not None
        else (*RELEASE, *selected),
    )


def unrun_of(ran: Verdict, *, missing: OrderedSequence[str]) -> Verdict:
    return amend(
        ran,
        to(
            Verdict,
            unrun=FrozenOrderedDict(
                *ran.unrun.items(),
                *(
                    (test, Reason(text=f"pytest collects no test {test}"))
                    for test in missing
                ),
            ),
        ),
    )


def judged(ran: Verdict | Unfound) -> Verdict:
    match ran:
        case Unfound(failed=failed):
            return failed
        case Verdict() as verdict:
            return verdict
        case _:
            assert_never(ran)


@std.effect.do
def collected_run(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
    failed: Verdict,
) -> std.effect.Steps[Verdict, OSError, Scope]:
    match (yield from uncollected(tree, selected=selected)):
        case Verdict() as verdict:
            return verdict
        case lost:
            pass
    if not lost:
        return failed
    kept = FrozenList.of(test for test in selected if test not in lost)
    ran = (
        judged((yield from pytest_verdict(tree, selected=kept)))
        if kept
        else Verdict(status=Passed())
    )
    return unrun_of(ran, missing=lost)


def test_problem(error: OSError) -> Verdict:
    return Verdict(status=Failed(reason=Reason(text=str(error))))


@std.effect.do
def tested(
    context: Context,
    *,
    selected: Iterable[str],
) -> std.effect.Steps[Verdict, Never, Scope]:
    match (yield from opened(context).merged()):
        case OSError() as error:
            return test_problem(error)
        case Verdict() as verdict:
            return verdict
        case tree:
            outcome = yield from (
                tested_in(tree, selected=selected) | test_problem
            )
            return outcome


@std.effect.do
def tested_in(
    tree: PythonTree,
    *,
    selected: Iterable[str],
) -> std.effect.Steps[Verdict, OSError, Scope]:
    tests = FrozenList.of(selected)
    files = FrozenOrderedSet.of(test_file(test) for test in tests)
    regular_files = yield from collected(
        regular(tree.project / file) for file in files
    )
    present = FrozenOrderedSet.of(compress(files, regular_files))
    missing = FrozenList.of(
        test for test in tests if test_file(test) not in present
    )
    runnable = FrozenList.of(test for test in tests if test not in missing)
    if missing and not runnable:
        return unrun_of(Verdict(status=Passed()), missing=missing)
    outcome = yield from judged_run(tree, selected=runnable)
    return unrun_of(outcome, missing=missing)


@std.effect.do
def judged_run(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, OSError, Scope]:
    match first := (yield from pytest_verdict(tree, selected=selected)):
        case Unfound(failed=failed) if tree.context.audit_pytest is not None:
            return failed
        case Unfound(failed=failed):
            retried = yield from collected_run(
                tree, selected=selected, failed=failed
            )
            return retried
        case Verdict():
            return first
        case _:
            assert_never(first)


def tests(
    context: Context,
    *,
    environment: ImportEnvironment,
) -> FrozenList[Check]:
    if environment is ImportEnvironment.ISOLATED:
        return FrozenList(
            Check(name="test", run=NO_LOCK, checkers=checkers_of(tested))
        )
    return FrozenList(
        Check(
            name="test",
            run=tested,
            checkers=checkers_of(tested),
            units=units.test_units(context),
            tools=tool_pins(context.project),
            shipped=TEST_PLUGINS,
            launches=Launches.PINNED,
            options=CheckOptions(
                toolchain=Toolchain.PINNED, workspace=Workspace.TRACKED_TREE
            ),
        )
    )


@step
@std.effect.do
def mutation_verdict(
    context: Context,
    *,
    scores: OrderedSequence[FunctionScore],
) -> std.effect.Steps[Verdict, Never]:
    outcome = mutmut_outcome(scores)
    verdict = yield from (context >> told(check="mutation", outcome=outcome))
    passed = FrozenOrderedSet.of(passing_functions(scores))
    owned = FrozenOrderedDict.of_pairs(function_findings(scores))
    return amend(
        verdict,
        to(
            Verdict,
            passed=passed,
            owned=owned,
        ),
    )


@std.result.do
def shell_only(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
) -> std.result.Steps[FrozenList[PurePosixPath], Malformed]:
    def shell_sources(
        cores: OrderedSequence[ModuleName],
    ) -> Iterator[PurePosixPath]:
        return (path for path in sources if purity.in_shell(path, cores=cores))

    manifest = yield from pyproject_loaded(context.project)
    cores = purity.core_modules(manifest)
    return FrozenList.of(shell_sources(cores))


@std.effect.do
def mutated(
    context: Context,
    *,
    shell: Iterable[PurePosixPath],
    definitions: Iterable[Definition],
) -> std.effect.Steps[Verdict, Never, Scope]:
    selected = FrozenList.of(definitions)
    patterns = mutant_patterns(selected)
    if not patterns:
        return Verdict(status=Passed())
    unmutated = FrozenList.of(escape(path.as_posix()) for path in shell)
    match (yield from opened(context).merged()):
        case OSError() as error:
            return test_problem(error)
        case Verdict() as verdict:
            return verdict
        case tree:
            pass
    match (
        yield from mutated_in(
            tree,
            definitions=selected,
            patterns=patterns,
            unmutated=unmutated,
        ).merged()
    ):
        case Malformed() as error:
            failed = yield from (
                context >> undecoded(check="mutation", error=error)
            )
            return failed
        case OSError() as error:
            return test_problem(error)
        case verdict:
            return verdict


@std.effect.do
def mutation_command(
    tree: PythonTree,
    argv: Iterable[str],
    *,
    log: Path,
    env: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> std.effect.Steps[int, Never]:
    done = yield from tree.called(
        argv,
        paths=(PREPARE.parent,),
        env=FrozenOrderedDict.of(env)
        | FrozenOrderedDict.of({
            MUTATION_WORKSPACE: str(tree.context.logs / "mutants")
        }),
        streams=MergedStreams(),
    )
    yield from kept(std.files.Log(log), text=done.stdout)
    return done.status


def mutation_prefix(tree: PythonTree) -> FrozenList[str]:
    runner = tree.source(Path(MUTMUT_RUNNER))
    return FrozenList(tree.python, str(runner))


@std.effect.do
def mutated_in(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    patterns: OrderedSequence[str],
    unmutated: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Malformed | OSError]:
    context = tree.context
    log = log_of(context, name="mutation")
    probe = yield from mutation_command(
        tree,
        (tree.python, "-c", FORK),
        log=log,
    )
    stop = stopped(probe, missing=failed_start(), failure=NO_FORK)
    if stop is not None:
        return stop
    yield from run_mutants(tree)
    match (
        yield from prepare_mutations(
            tree, definitions=definitions, unmutated=unmutated
        )
    ):
        case Verdict() as verdict:
            return verdict
        case work:
            pass
    if work is not None and not work.selected:
        scored = yield from score_mutants(
            tree, definitions=definitions, work=work
        )
        return scored
    trial = yield from tried_mutants(
        tree,
        patterns=patterns,
        work=work,
        unmutated=unmutated,
    )
    result = yield from mutants_judged(
        tree, definitions=definitions, trial=trial
    )
    return result


@stateful
class MutationTrial:
    status: int
    work: MutationWork | None
    killers: Path | None
    unmutated: FrozenList[str]


@std.effect.do
def tried_mutants(
    tree: PythonTree,
    *,
    patterns: OrderedSequence[str],
    work: MutationWork | None,
    unmutated: OrderedSequence[str],
) -> std.effect.Steps[MutationTrial, OSError]:
    context = tree.context
    run_log = context.logs / "mutmut-run"
    yield from removed_file(run_log)
    if work is not None:
        killers = yield from (
            allocate_directory(prefix="mutmut-killers.", inside=context.logs)
            >> canonical
        )
        coverage = yield from mutation_coverage(
            work,
            path=killers / "coverage.json",
            context=context,
            unmutated=unmutated,
        )
    else:
        killers = None
        coverage = None
    argv = (
        *mutation_prefix(tree),
        *mutmut_run(
            unmutated,
            patterns=work.selected if work is not None else patterns,
            jobs=context.jobs,
            plugin=str(tree.source(KILLERS)) if killers is not None else None,
            coverage=coverage,
        ),
    )
    status = yield from mutation_command(
        tree,
        argv,
        log=run_log,
        env=FrozenOrderedDict[str, str]((KILLERS_DIR, str(killers)))
        if killers is not None
        else FrozenOrderedDict(),
    )

    return MutationTrial(
        status=status,
        work=work,
        killers=killers,
        unmutated=FrozenList.of(unmutated),
    )


@std.effect.do
def generated_mutants(
    tree: PythonTree,
    *,
    unmutated: OrderedSequence[str],
) -> std.effect.Steps[Verdict | None, Malformed | OSError]:
    context = tree.context
    version = context.logs / MUTMUT_VERSION
    if (yield from regular(version)):
        return None
    argv = (
        tree.python,
        str(tree.source(PREPARE)),
        str(context.jobs),
        *unmutated,
    )
    log = log_of(context, name="mutation")
    if (yield from mutation_command(tree, argv, log=log)):
        return FAILED
    match (yield from types_filtered(tree).merged()):
        case None:
            return None
        case rejected:
            yield from removed_file(version)
            match rejected:
                case Verdict():
                    return rejected
                case failure:
                    yield from Err(failure)
    return None


@std.effect.do
def prepare_mutations(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    unmutated: OrderedSequence[str],
) -> std.effect.Steps[MutationWork | Verdict | None, Malformed | OSError]:
    context = tree.context
    plan_mutations = context.plan_mutations
    if plan_mutations is None:
        return None
    if rejected := (yield from generated_mutants(tree, unmutated=unmutated)):
        return rejected
    prepared = partial(
        ready_mutations,
        tree,
        definitions=definitions,
        plan_mutations=plan_mutations,
        unmutated=unmutated,
    )
    work = yield from prepared()
    if not needs_coverage_discovery(work):
        return work
    coverage = yield from coverage_discovery(
        context,
        path=context.logs / "coverage-discovery.json",
        unmutated=unmutated,
    )
    argv = (
        *mutation_prefix(tree),
        *mutmut_run(
            unmutated,
            patterns=(),
            jobs=context.jobs,
            coverage=coverage,
        ),
    )
    log = log_of(context, name="mutation")
    if (yield from mutation_command(tree, argv, log=log)):
        return FAILED
    discovered = yield from prepared()
    return (
        FAILED
        if isinstance(discovered, MutationWork)
        and discovered.membership is MembershipStatus.PENDING
        else discovered
    )


@std.effect.do
def types_filtered(
    tree: PythonTree,
) -> std.effect.Steps[Verdict | None, OSError | Malformed]:
    context = tree.context
    sources = yield from scanned_sources(context.logs)
    if not sources:
        return None
    check_types = type_checked(
        amend(context, to(Context, project=tree.project)),
        check="mutation",
        prefix="mutants-",
        files=FrozenList.of(
            PurePosixPath(context.logs / source) for source in sources
        ),
        interpreter=tree.python,
    )
    match (yield from check_types):
        case Verdict() as verdict:
            return verdict
        case _:
            pass
    report = yield from (
        context >> tool_output(name="mutants-basedpyright.json")
    )
    findings = yield from type_findings(report, root=context.logs)
    count = yield from filtered_sources(context.logs, findings=findings)
    log = log_of(context, name="mutation")
    yield from (f"{count.text()}\n".encode() >> std.files.Log(log))
    return None


def needs_coverage_discovery(work: MutationWork | Verdict) -> bool:
    return (
        isinstance(work, MutationWork)
        and work.coverage_provider is CoverageProvider.EXTERNAL
        and work.membership is MembershipStatus.PENDING
        and work.plan.recorded is None
        and bool(work.selected or work.plan.kept)
    )


@std.effect.do
def ready_mutations(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    plan_mutations: PlanMutations,
    unmutated: OrderedSequence[str],
) -> std.effect.Steps[MutationWork | Verdict, Malformed | OSError]:
    match (
        yield from (
            tree
            >> planned_mutations(
                definitions=definitions,
                plan_mutations=plan_mutations,
                unmutated=unmutated,
            )
        )
    ):
        case (
            MutationWork(
                coverage_provider=CoverageProvider.EXTERNAL,
                membership=MembershipStatus.PENDING,
            ) as work
        ):
            witness = yield from recorded_coverage(
                tree.context, work.candidates
            )
            return amend(
                work,
                to(
                    MutationWork,
                    plan=amend(work.plan, to(MutationPlan, recorded=witness)),
                ),
            )
        case MutationDecodeFailure(error=error):
            failure = yield from (
                tree.context >> undecoded(check="mutation", error=error)
            )
            return failure
        case work:
            return work


def undecided(
    failure: Malformed | MutationDecodeFailure,
) -> Result[MutationDecodeFailure, Malformed]:
    match failure:
        case MutationDecodeFailure():
            return Ok(failure)
        case _:
            return Err(failure)


@blocking.step
@do
def planned_mutations(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    plan_mutations: PlanMutations,
    unmutated: OrderedSequence[str],
) -> Steps[MutationWork | MutationDecodeFailure, Malformed]:
    context = tree.context
    effective = effective_coverage(context, unmutated=unmutated)
    recorded = (
        None
        if effective is not None
        else recorded_membership(context, unmutated=unmutated)
    )
    execution = yield from execution_stamp(
        context, artifacts=context.logs, excluded=unmutated
    )

    work = yield from (
        mutation_work(
            context.logs,
            definitions=definitions,
            plan_mutations=plan_mutations,
            coverage=CoverageMembership(
                native=FrozenOrderedDict.of_pairs(effective)
                if effective is not None
                else None,
                recorded=FrozenOrderedDict.of_pairs(recorded)
                if recorded is not None
                else None,
            ),
            execution=execution,
        )
        | undecided
    )
    return work


@blocking.step
def inputs_digest(
    context: Context,
    *,
    contents: OrderedSequence[bytes],
) -> str | None:
    snapshot = coverage_context_stamp(context)
    if not snapshot:
        return None
    digest = sha256(snapshot.encode())
    for content in contents:
        digest.update(sha256(content).digest())
    return digest.hexdigest()


@std.effect.do
def mutant_inputs(context: Context) -> std.effect.Steps[str | None, OSError]:
    if context.plan_mutations is None:
        return None
    scripts = (PREPARE, Path(MUTMUT_RUNNER), *FILTERS, Path(__file__))
    contents = yield from collected(
        script >> std.files.read for script in scripts
    )
    digest = yield from (context >> inputs_digest(contents=contents))
    return digest


@blocking.step
@do
def reusable_generation(
    project: Path,
    *,
    inputs: str | None,
) -> Steps[bool, Malformed]:
    if inputs is None:
        return False
    previous = yield from readable(project, path=MUTANT_INPUTS)
    if previous != inputs:
        return False
    version = yield from readable(project, path=MUTMUT_VERSION)
    return bool(version)


@std.effect.effect
async def removed_file(path: Path) -> Result[None, OSError]:
    match await (path >> std.files.unlinked):
        case Err(FileNotFoundError()):
            return Ok(None)
        case result:
            return result


@std.effect.do
def reset_mutants(
    project: Path,
    *,
    inputs: str | None,
) -> std.effect.Steps[None, OSError]:
    folder = project / "mutants"
    yield from (folder >> blocking.step(removed))
    yield from (folder >> std.files.ensured_directory)
    if inputs is not None:
        yield from (inputs.encode() >> std.files.File(project / MUTANT_INPUTS))


@std.effect.do
def run_mutants(
    tree: PythonTree,
) -> std.effect.Steps[None, Malformed | OSError]:
    context = tree.context
    project = context.logs
    inputs = yield from mutant_inputs(context)
    previous = yield from (project >> text_read(path=MUTANTS_RUN))
    run_stamp = inputs if inputs is not None else str(context.logs)
    if previous == run_stamp:
        return None
    marker = run_stamp.encode() >> std.files.File(project / MUTANTS_RUN)
    reusable = yield from (project >> reusable_generation(inputs=inputs))
    if not reusable:
        yield from reset_mutants(project, inputs=inputs)
    yield from marker
    return None


@std.effect.do
def mutants_judged(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    trial: MutationTrial,
) -> std.effect.Steps[Verdict, Malformed | OSError]:
    context = tree.context
    told_run = yield from (context.logs / "mutmut-run" >> std.files.read)
    log = log_of(context, name="mutation")
    yield from (told_run >> std.files.Log(log))
    if NOTHING_MATCHES in told_run and trial.work is None:
        return Verdict(status=Passed())
    if trial.status:
        return FAILED
    outcome = yield from score_mutants(
        tree, definitions=definitions, work=trial.work, trial=trial
    )
    return outcome


@std.effect.do
def observed_work(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    trial: MutationTrial,
) -> std.effect.Steps[MutationWork | None, Malformed | OSError]:

    work = trial.work
    plan_mutations = tree.context.plan_mutations
    if (
        work is None
        or work.membership is MembershipStatus.VERIFIED
        or work.coverage_provider is CoverageProvider.MUTMUT
        or plan_mutations is None
    ):
        return work
    match (
        yield from ready_mutations(
            tree,
            definitions=definitions,
            plan_mutations=plan_mutations,
            unmutated=trial.unmutated,
        )
    ):
        case MutationWork() as updated:
            return updated
        case _:
            return work


@std.effect.do
def score_mutants(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    work: MutationWork | None,
    trial: MutationTrial | None = None,
) -> std.effect.Steps[Verdict, Malformed | OSError]:
    context = tree.context
    modules = FrozenOrderedSet.of(each.path for each in definitions)
    metadata = yield from (
        context.logs
        >> blocking.step(module_metadata)(modules=modules)
        >> reused(work=work)
    )
    ran = MutmutRun(metadata=FrozenOrderedDict.of(metadata))
    scores = yield from judge_mutmut(ran, definitions=definitions)
    durations = FrozenOrderedDict.of_pairs(
        measured_scopes(scores, run=ran, work=work)
    )
    if trial is not None and work is not None and trial.killers is not None:
        updated = yield from observed_work(
            tree, definitions=definitions, trial=trial
        )
        if updated is not None:
            yield from (
                ran
                >> observed(
                    definitions=definitions,
                    selected=FrozenOrderedSet.of(work.selected),
                    killers=trial.killers,
                    plan=updated.plan,
                )
            )
    verdict = yield from (context >> mutation_verdict(scores=scores))
    return amend(
        verdict,
        to(
            Verdict,
            duration_by_scope=durations,
            unrun=FrozenOrderedDict.of_pairs(
                (each.definition.scope, Reason(text=unfinished.text()))
                for each in scores
                if (unfinished := next(each.unjudged(), None)) is not None
            ),
        ),
    )


def mutation(
    context: Context,
    *,
    environment: ImportEnvironment,
    sources: OrderedSequence[PurePosixPath],
) -> FrozenList[Check]:
    if not sources:
        return FrozenList()
    if environment is ImportEnvironment.ISOLATED:
        return FrozenList(
            Check(name="mutation", run=NO_LOCK, checkers=checkers_of(mutated))
        )
    match shell_only(context, sources=sources):
        case Ok(shell):
            pass
        case failure:
            failed = Verdict(
                status=Failed(reason=Reason(text=failure.error.message))
            )
            return FrozenList(
                Check(
                    name="mutation", run=failed, checkers=checkers_of(mutated)
                )
            )
    return FrozenList(
        Check(
            name="mutation",
            run=PerDefinition(
                run=partial(mutated, shell=shell),
            ),
            checkers=checkers_of(mutated),
            shipped=TEST_PLUGINS,
            units=units.mutation(
                FrozenList.of(path for path in sources if path not in shell),
            ),
            tools=tool_pins(context.project),
            options=CheckOptions(
                workspace=Workspace.TRACKED_TREE,
                jobs=JobAllocation.SHARED,
                toolchain=Toolchain.PINNED,
            ),
        )
    )


STANDARD_MODULES: Final = FrozenList.of(sorted(stdlib_module_names))


@std.effect.do
def guarded_calls(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Outcome, Malformed]:
    root = context.project
    manifest = yield from sourced_pyproject(context)
    exceptions = yield from (context.project >> exceptions_read)
    sources = yield from (root >> texts_read(paths=files))
    return vendor_calls.run(
        manifest,
        sources=sources,
        exceptions=exceptions,
        standard=STANDARD_MODULES,
    )


def rule_scans(
    files: OrderedSequence[PurePosixPath],
    *,
    declared: Pyproject,
) -> FrozenList[scanning.Scan]:
    return FrozenList(
        scanning.Scan(
            config=HOME / RULES_CONFIG,
            files=FrozenOrderedSet.of(files),
            item_matching=scanning.ItemMatching.UNNAMED,
        ),
        scanning.Scan(
            config=HOME / RULES_CORE_CONFIG,
            files=FrozenOrderedSet.of(purity.core_paths(declared, paths=files)),
            item_matching=scanning.ItemMatching.UNNAMED,
        ),
    )


@do
def rule_project(
    context: Context,
) -> Steps[tuple[Pyproject, ProjectRole | None], Malformed]:
    project = yield from pyproject_loaded(context.project)
    role = yield from project_role(context, part=project)
    return project, role


@std.effect.do
def rule_report(
    context: Context,
    *,
    scans: OrderedSequence[scanning.Scan],
) -> std.effect.Steps[str, Verdict]:
    match scanning.with_project(context, scans=scans):
        case Ok(widened):
            report = yield from scanning.ast_grep_report(context, scans=widened)
            return report
        case clashes:
            verdict = yield from (
                context >> told(check="rules", outcome=clashes.error)
            )
            stop = yield from Err(verdict)
            return stop


@std.effect.do
def scanned(
    context: Context,
    *,
    files: Iterable[PurePosixPath],
    selected: Iterable[str],
) -> std.effect.Steps[Verdict, Never]:
    match rule_project(context):
        case Ok((project, project_kind)):
            pass
        case failure:
            failure = yield from (
                context >> undecoded(check="rules", error=failure.error)
            )
            return failure
    available = FrozenList.of(files)
    chosen = FrozenList.of(scanning.picked(available, selected=selected))
    match (
        yield from rule_report(
            context, scans=rule_scans(chosen, declared=project)
        ).merged()
    ):
        case Verdict() as verdict:
            return verdict
        case report:
            pass
    policy = banned.RuleScope(
        unchecked=FrozenList.of(
            FrozenOrderedSet.of(available) - FrozenOrderedSet.of(chosen)
        ),
        role=project_kind,
        interfaces=project.tools.interfaces,
        shell=FrozenOrderedSet.of(purity.shell_paths(project, paths=chosen)),
    )
    owned = FrozenOrderedSet.of(map(package_of, available))
    judge = partial(
        banned_judged,
        context,
        report=report,
        files=chosen,
        owned=owned,
        policy=policy,
    )
    verdict = yield from (context >> ruled(check="rules", judge=judge))
    return verdict


@std.effect.do
def rewrite_sources(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Verdict | Malformed]:
    project = yield from (context.project >> pyproject_read)
    exceptions = yield from (context.project >> exceptions_read)
    verdict = yield from vendor_fixes.fixed(
        context,
        scans=rule_scans(files, declared=project),
        exceptions=exceptions,
    )
    return verdict


@std.effect.do
def rules_rewritten(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Never]:
    match (yield from rewrite_sources(context, files=files).merged()):
        case Malformed() as error:
            failure = yield from (
                context >> undecoded(check="rules", error=error)
            )
            return failure
        case verdict:
            return verdict


def python_rule_paths(
    *,
    shipped: RuleFiles,
) -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict.of(shipped()) | FrozenOrderedDict.of({
        **FrozenOrderedDict.of_pairs(
            (rule, PurePosixPath(HOME) / "rules/direct_io.py")
            for rule in direct_io.GUIDANCE
        ),
        THREAD_DISPATCH: PurePosixPath(HOME) / "rules/thread_dispatch.py",
        STARTS_OWN_PROGRAM: PurePosixPath(HOME) / "rules/suite_boundaries.py",
        IMPORT_THE_NAME: PurePosixPath(HOME) / "rules/module_reach.py",
        NO_COLLECTIONS_MODULE: PurePosixPath(HOME)
        / "rules/collections_imports.py",
        **FrozenOrderedDict.of_pairs(
            (rule, PurePosixPath(HOME) / "rules/deterministic_tests.py")
            for rule in DETERMINISTIC_TEST_RULE_IDS
        ),
    })


def rewriting(check: Check, *, files: OrderedSequence[PurePosixPath]) -> Check:
    grain = check.units.grain
    match check.name, grain:
        case "rules", PerRule() as rule_grain:
            pass
        case _:
            return check
    shadowed = FrozenList.of(hook_bases.shadowed(files))
    selected = amend(
        rule_grain,
        to(
            PerRule,
            arguments=FrozenOrderedDict.of_pairs(
                (rule, shadowed) for rule in hook_bases.FRAMEWORK_RULES
            ),
            rules=partial(python_rule_paths, shipped=rule_grain.rules),
        ),
    )
    adjusted = amend(
        check.units,
        to(
            Units,
            grain=selected,
            config=FrozenList(*check.units.config, units.LOCK),
        ),
    )
    return amend(
        check,
        to(
            Check,
            units=adjusted,
            fix=Whole(run=partial(rules_rewritten, files=files)),
        ),
    )


@do
def banned_judged(
    context: Context,
    *,
    report: str,
    files: OrderedSequence[PurePosixPath],
    owned: Iterable[str],
    policy: banned.RuleScope,
) -> Steps[Outcome, Malformed]:
    rule_exceptions = yield from exceptions_at(context.project)
    sources = yield from readable_texts(context.project, paths=files)
    named = FrozenOrderedSet.of(
        ast_grep.named_files(files, exceptions=rule_exceptions)
    )
    records = schemas.known(DECODERS, wanted=ast_grep.wanted(report))
    named_sources = FrozenOrderedDict.of_pairs(
        (path, text) for path, text in sources.items() if path in named
    )
    items = FrozenList.of(sources_items(named_sources))
    matches = yield from ast_grep.located(report, items=items, records=records)
    suites = yield from end_to_end_at(context)
    if suites.problems:
        return summarized(suites.problems)
    existing = structured_fields.reported(
        matches, sources=sources, shell=policy.shell
    )
    candidates = started(
        suite_boundaries.process_matches(sources, existing=existing),
        suites=suites.suites,
    )
    index = project_index(context.project)
    loops = without_duplicate_loop_findings(
        candidates, sources=sources, index=index
    )
    chosen = runtime_inputs.without_overlays(
        loops, sources=sources, index=index
    )
    imported = FrozenList.of(
        import_matches(chosen, sources=sources, interfaces=policy.interfaces)
    )
    provided = (
        available(
            context,
            role=policy.role,
            requested=FrozenOrderedSet(std_api.BLOCKING),
        )
        if any(
            "to_thread" in text or "resolve" in text
            for text in sources.values()
        )
        else policy.provided
    )
    return banned.run(
        imported,
        sources=sources,
        exceptions=rule_exceptions,
        standard=FrozenList(*STANDARD_MODULES, *owned),
        scope=amend(policy, to(RuleScope, provided=provided)),
    )


@do
def symbol_rules_judged(
    context: Context,
    *,
    files: Iterable[PurePosixPath],
) -> Steps[Outcome, Malformed]:
    manifest = yield from pyproject_loaded(context.project)
    root = context.project
    exceptions = yield from exceptions_at(context.project)
    sources = yield from readable_texts(context.project, paths=files)
    suites = yield from end_to_end_at(context)
    if suites.problems:
        return summarized(suites.problems)
    shell = FrozenOrderedSet.of(purity.shell_paths(manifest, paths=sources))
    role = yield from project_role(context, part=manifest)
    return symbol_rules.run(
        root.absolute(),
        sources=sources,
        exceptions=exceptions,
        index=project_index(root),
        policy=symbol_rules.Policy(
            provided=available(
                context, role=role, requested=std_api.SYMBOL_APIS
            ),
            decorators=manifest.tools.record_decorators,
            shell=shell,
            suites=FrozenOrderedSet.of(item.path for item in suites.suites),
        ),
    )


@std.effect.do
def overlaps_checked(
    context: Context,
    *,
    prepared: OrderedMapping[PurePosixPath, failure_probes.Overlay],
) -> std.effect.Steps[FrozenList[failure_overlap.Candidate], Malformed, Scope]:
    config = yield from types_config(context)
    path = (
        context.project / config
        if config == Path(PYPROJECT)
        else config / "pyrightconfig.json"
    )
    name = "failure-overlap-environment"
    status = yield from into(
        context,
        check=FAILURE_OVERLAP,
        name=name,
        argv=("uv", "run", "--frozen", "-q", "python", "-c", ENVIRONMENT),
    )
    if status:
        yield from Err(
            Malformed(
                message="could not resolve the project interpreter for failure overlap"
            )
        )
    root = context.project.absolute()

    def confirmed(
        diagnostics_by_file: ProbeResults,
    ) -> Result[FrozenList[failure_overlap.Candidate], Malformed]:
        return failure_probes.confirmed(
            prepared,
            reported=FrozenOrderedDict.of_pairs(
                (PurePosixPath(file.relative_to(root)), diagnostics)
                for file, diagnostics in diagnostics_by_file.items()
            ),
        )

    interpreter = yield from (context >> tool_output(name=name))
    reported = yield from analyze_overlays(
        context,
        pythonpath=interpreter.strip(),
        config=path.as_posix(),
        overlays=FrozenOrderedDict.of_pairs(
            (root / file, each.text) for file, each in prepared.items()
        ),
    )
    findings = yield from confirmed(reported)
    return findings


@std.effect.do
def failure_overlap_judged(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Outcome, Malformed | MissingTypeStubsError, Scope]:
    excepted = yield from (context.project >> exceptions_read)
    root = context.project.absolute()
    sources = yield from (root >> texts_read(paths=files))

    def overlays() -> OrderedMapping[PurePosixPath, failure_probes.Overlay]:
        index = partial(indexed, root=root)
        candidates = FrozenList.of(
            failure_overlap.candidates(sources, index=index)
        )
        return failure_probes.overlays(sources=sources, candidates=candidates)

    prepared = yield from blocking.call(
        std.result.catching(MissingTypeStubsError)(overlays)
    )
    confirmed = (
        (yield from overlaps_checked(context, prepared=prepared))
        if prepared
        else FrozenList[failure_overlap.Candidate]()
    )
    return failure_overlap.outcome(
        confirmed,
        paths=FrozenList.of(sources),
        exceptions=excepted,
    )


@do
def bool_rules_judged(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> Steps[Outcome, Malformed]:
    root = context.project.absolute()
    manifest = yield from pyproject_loaded(context.project)
    exceptions = yield from exceptions_at(context.project)
    sources = yield from readable_texts(context.project, paths=files)
    shell = FrozenOrderedSet.of(purity.shell_paths(manifest, paths=files))
    return bool_rules.run(
        root,
        sources=sources,
        shell=shell,
        exceptions=exceptions,
        index=project_index(root),
    )


@std.effect.do
def dependency_folders(
    context: Context,
    *,
    taken: Snapshot,
    manifest: Pyproject,
) -> std.effect.Steps[FrozenList[PurePosixPath], Malformed]:
    root = yield from canonical(taken.root)
    resolved = yield from (
        dependencies(context, own=manifest) >> each(canonical, at_once=None)
    )
    return FrozenList.of(
        PurePosixPath(place.relative_to(root))
        for place in resolved
        if place.is_relative_to(root)
    )


@blocking.step
@do
def declared_use(
    place: Path,
    *,
    member: Pyproject | None,
    dependent: PurePosixPath,
    folder: PurePosixPath,
    name: str,
) -> Steps[Use | None, Malformed]:
    declared = (
        Ok(member) if member is not None else (yield from pyproject_at(place))
    )
    return dependent_use(
        declared, dependent=dependent, folder=folder, name=name
    )


@std.effect.do
def dependents(
    taken: Snapshot,
    *,
    folder: PurePosixPath,
    name: str,
    members: OrderedMapping[Path, Pyproject],
) -> std.effect.Steps[FrozenList[tuple[PurePosixPath, Use]], Malformed]:
    @std.effect.do
    def use_at(
        dependent: PurePosixPath,
    ) -> std.effect.Steps[tuple[PurePosixPath, Use | None], Malformed]:
        place = yield from canonical(taken.root / dependent)
        use = yield from (
            place
            >> declared_use(
                member=members.get(place),
                dependent=dependent,
                folder=folder,
                name=name,
            )
        )
        return dependent, use

    uses = yield from (
        Ok(manifest_folders(taken, folder=folder)) >> each(use_at, at_once=None)
    )
    return FrozenList.of(
        (dependent, use) for dependent, use in uses if use is not None
    )


@std.effect.do
def caller_entries(
    context: Context,
    *,
    side: Side,
) -> std.effect.Steps[FrozenList[Entry], Malformed]:
    match context.snapshot:
        case Ok(taken):
            pass
        case _:
            return FrozenList()
    folder = folder_of(taken)
    manifest = yield from sourced_pyproject(context)
    dependency_paths = yield from dependency_folders(
        context, taken=taken, manifest=manifest
    )
    manifests = yield from member_manifests(context)
    depending = yield from dependents(
        taken, folder=folder, name=manifest.name, members=manifests
    )
    return FrozenList(
        *own_callers(taken, side=side),
        *(
            entry
            for found in dependency_paths
            for entry in python_entries(taken, folder=found, side="sources")
        ),
        *(
            entry
            for found, use in depending
            for entry in python_entries(
                taken,
                folder=found,
                side=called_side(use),
            )
        ),
    )


@std.effect.do
def callers(
    context: Context,
    *,
    side: Side,
) -> std.effect.Steps[FrozenList[PurePosixPath], Malformed]:
    match context.snapshot:
        case Ok(taken):
            pass
        case _:
            return FrozenList()

    entries = yield from caller_entries(context, side=side)
    folder = folder_of(taken)
    return FrozenList.of(
        PurePosixPath(relpath(entry.path, folder)) for entry in entries
    )


@std.effect.do
def vultured(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    side: Side,
) -> std.effect.Steps[Outcome, Malformed]:
    cwd = context.project
    excepted = yield from (cwd >> exceptions_read)
    paired = pairs_tests(side, entries=excepted.entries, paths=files)
    caller_paths = yield from callers(context, side=side)
    test_paths = (yield from callers(context, side="tests")) if paired else None
    manifest = yield from (cwd >> pyproject_read)
    used_by = yield from (cwd >> used_by_read)
    role = yield from project_role(context, part=manifest)
    sources = yield from (
        cwd >> texts_read(paths=(*files, *caller_paths, *(test_paths or ())))
    )

    def judged(users: UsedBy | None) -> Outcome:
        return unused.swept(
            side,
            paths=files,
            reach=unused.Reach(
                callers=caller_paths,
                tests=test_paths,
                loaded=unused.loaded_names(
                    manifest, paths=files, sources=sources, used_by=users
                ),
            ),
            sources=sources,
            excepted=excepted,
        )

    strict = judged(used_by)
    if role != "runtime" or used_by is None:
        return strict
    return unused.advised(judged(None), strict=strict)


def rules(context: Context) -> FrozenOrderedDict[str, Rule[SourceJudge]]:
    inspect_immutability = partial(
        immutability.run,
        index=partial(indexed, root=context.project),
    )
    return FrozenOrderedDict.of({
        "immutability": Rule[SourceJudge](
            judge=partial(
                judge_sources(sourced),
                judge=inspect_immutability,
            ),
            units=units.RECORD_RULES,
            launches=Launches.NONE,
        ),
        "symbol-rules": Rule[SourceJudge](
            judge=judge_sources(symbol_rules_judged),
            units=units.SYMBOL_RULES,
            launches=Launches.NONE,
        ),
        FAILURE_OVERLAP: Rule[SourceJudge](
            judge=failure_overlap_judged,
            units=units.FAILURE_OVERLAP,
            tools=FrozenList("BASEDPYRIGHT"),
            launches=Launches.PINNED,
        ),
        "bool-rules": Rule[SourceJudge](
            judge=judge_sources(bool_rules_judged),
            units=units.BOOLEAN_RULES,
            launches=Launches.NONE,
        ),
        "purity": Rule[SourceJudge](
            judge=pure,
            units=units.purity(context),
            launches=Launches.PINNED,
        ),
        "structure": Rule[SourceJudge](
            judge=partial(judge_sources(sourced), judge=structure.run),
            units=units.SOURCED,
            launches=Launches.NONE,
        ),
        GUARDED_VENDOR_CALLS: Rule[SourceJudge](
            judge=guarded_calls,
            units=units.guarded(context),
            launches=Launches.PINNED,
        ),
        CLI_MAIN: Rule[SourceJudge](
            judge=judge_sources(cli_main_judged),
            units=units.CLI_MAIN,
            launches=Launches.NONE,
        ),
        "unused": Rule[SourceJudge](
            judge=partial(vultured, side="sources"),
            units=units.UNUSED,
            side="sources",
            tools=FrozenList("VULTURE"),
            launches=Launches.PINNED,
        ),
        "unused-tests": Rule[SourceJudge](
            judge=partial(vultured, side="tests"),
            units=units.UNUSED,
            side="tests",
            tools=FrozenList("VULTURE"),
            launches=Launches.PINNED,
        ),
    })


def rule_check(check: str, *, row: Rule[SourceJudge], found: Sides) -> Check:
    judged = partial(checked, check=check, judge=row.judge, files=found.files())
    return Check(
        name=check,
        run=Whole(run=judged),
        checkers=checkers_of(judged),
        units=row.units,
        tools=row.tools,
        side=row.side,
        launches=row.launches,
    )


@do
def shell_import_findings(context: Context) -> Steps[Outcome, Malformed]:
    manifest = yield from pyproject_loaded(context.project)
    sources = yield from readable_texts(
        context.project, paths=sides_of(context).sources
    )
    return shell_architecture.inspect_shell(manifest, sources=sources)


@std.effect.do
def imports_checked(
    context: Context,
    *,
    argv: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    status = yield from appended(
        context,
        argv=argv,
        log=log_of(context, name="imports"),
        env=FrozenOrderedDict.of_pairs(
            (str(pin), version)
            for pin, version in context.pins.versions().items()
        ),
    )
    match shell_import_findings(context):
        case Ok(outcome) if outcome.status:
            verdict = yield from (
                context >> told(check="imports", outcome=outcome)
            )
            return verdict
        case Ok():
            return exited(
                status,
                missing=NO_UV if next(iter(argv), None) == "uv" else NO_UVX,
            )
        case failure:
            failure = yield from (
                context >> undecoded(check="imports", error=failure.error)
            )
            return failure


def imports(
    context: Context,
    *,
    environment: ImportEnvironment,
) -> FrozenList[Check]:
    if "tool.importlinter" not in logged_text(
        context.project / PYPROJECT
    ) and readable(context.project, path=PurePosixPath(CONTRACTS)) == Ok(None):
        return FrozenList()
    argv = import_linter(context.pins, environment=environment)
    parsed = pyproject_loaded(context.project)
    staged = isinstance(parsed, Ok) and bool(
        shell_containers(parsed.value.tools.import_linter)
    )
    step = partial(imports_checked, argv=argv)
    return FrozenList(
        Check(
            name="imports",
            run=Whole(run=step) if staged else Command(argv=argv),
            checkers=checkers_of(step) if staged else checkers_of(imports),
            units=units.IMPORTS,
            tools=FrozenList("IMPORT_LINTER"),
            launches=Launches.PINNED,
            options=CheckOptions(
                toolchain=Toolchain.PINNED
                if environment is ImportEnvironment.LOCKED
                else Toolchain.SYSTEM
            ),
        )
    )


def tools(
    _standards: str,
    *,
    project: str,
) -> Result[FrozenList[Tool], Malformed]:
    _ = project
    return Ok(FrozenList(metrics.SCC))


def toolchain(context: Context) -> str:
    return " ".join((f"UV={context.pins.UV}", f"PYTHON={context.pins.PYTHON}"))


@std.effect.do
def checks(context: Context) -> std.effect.Steps[FrozenList[Check], Never]:
    environment = (
        ImportEnvironment.LOCKED
        if (yield from locked(context))
        else ImportEnvironment.ISOLATED
    )
    declared = yield from (context >> declared_checks(environment=environment))
    return declared


@blocking.step
def declared_checks(
    context: Context,
    *,
    environment: ImportEnvironment,
) -> FrozenList[Check]:
    found = sides_of(context)
    shipped = ruff_shipped(context)
    paths = found.files()
    policy = partial(
        policies.policed,
        standard=STANDARD_POLICY,
    )
    scan = partial(scanned, files=paths)
    return FrozenList(
        *(
            rewriting(check, files=paths)
            for check in repository_checks(
                context,
                policy=policy,
                scan=scan,
                rule_config=FrozenList(
                    nearest(PYPROJECT.as_posix()), units.ROLE, units.PART_ROLE
                ),
                shipped=policies.shipped_standards(
                    STANDARD_POLICY.configuration,
                    standards=HOME,
                ),
            )
        ),
        Check(
            name="format",
            run=Whole(run=partial(formatted, mode=Formatting.CHECK)),
            checkers=checkers_of(formatted),
            units=units.FORMAT,
            tools=FrozenList("RUFF"),
            launches=Launches.PINNED,
            shipped=shipped,
            fix=Whole(run=partial(formatted, mode=Formatting.FIX)),
        ),
        Check(
            name="lint",
            run=Whole(run=partial(linted, sources=paths)),
            checkers=checkers_of(linted),
            units=units.LINT,
            tools=FrozenList("RUFF"),
            launches=Launches.PINNED,
            shipped=shipped,
            fix=Whole(run=partial(relinted, sources=paths)),
        ),
        types(context, environment=environment, files=paths),
        *tests(context, environment=environment),
        *(
            rule_check(check, row=row, found=found)
            for check, row in rules(context).items()
            if found.has(row.side)
        ),
        *imports(context, environment=environment),
        *mutation(context, environment=environment, sources=found.sources),
        metrics.duplication(context, formats="python"),
        metrics.volume("py,pyw"),
    )


GUIDED: Final = FrozenOrderedDict.of({
    **bool_rules.GUIDANCE,
    **direct_io.GUIDANCE,
    **thread_dispatch.GUIDANCE,
    **runtime_entry.GUIDANCE,
    **runtime_inputs.GUIDANCE,
    **validation.GUIDANCE,
    **toml_schemas.GUIDANCE,
    **record_defaults.GUIDANCE,
    **external_records.GUIDANCE,
    **record_input.GUIDANCE,
    **iterator_input.GUIDANCE,
    **record_order.GUIDANCE,
    **metadata_calls.GUIDANCE,
    **metric_exports.GUIDANCE,
    **retired_commands.GUIDANCE,
    **shared_cpus.GUIDANCE,
    **deterministic_tests.GUIDANCE,
    **suite_boundaries.GUIDANCE,
    **purity.GUIDANCE,
    **enum_rules.GUIDANCE,
    **failure_overlap.GUIDANCE,
    **module_sentinels.GUIDANCE,
    **nested_calls.GUIDANCE,
    **chained_get.GUIDANCE,
    **web_literals.GUIDANCE,
    **collection_calls.GUIDANCE,
    **collection_returns.GUIDANCE,
    CLI_MAIN: cli_main.GUIDE,
    **immutability.GUIDANCE,
    **record_fields.GUIDANCE,
    **record_variants.GUIDANCE,
    **report_records.GUIDANCE,
    **report_tables.GUIDANCE,
    **host_paths.GUIDANCE,
    **single_argument.GUIDANCE,
    **retry_loops.GUIDANCE,
    **step_composition.GUIDANCE,
    **utf8_json.GUIDANCE,
    **codec_inputs.GUIDANCE,
    **command_pipeline.GUIDANCE,
    **collection_pipeline.GUIDANCE,
    **specialise.GUIDANCE,
    **string_dispatch.GUIDANCE,
    **structure.GUIDANCE,
    **vendor_calls.GUIDANCE,
    **vulture.GUIDANCE,
})


def teaching(_standards: str) -> Teaching:
    return profiles.teaching(
        HOME,
        configs=(RULES_CONFIG,),
        core_configs=(RULES_CORE_CONFIG,),
        profile=PYTHON_STANDARD,
        guided=GUIDED,
    )


def exploration(
    context: Context,
    /,
    *,
    targets: OrderedSequence[str],
) -> Command:
    return Command(
        argv=FrozenList(
            *UV_RUN,
            "python",
            "-m",
            "pytest",
            *HYPOTHESIS,
            "-p",
            "no:cacheprovider",
            "-x",
            "-m",
            "hypothesis",
            "--standards-hypothesis-profile=explore",
            "--hypothesis-show-statistics",
            "--",
            *targets,
        ),
        env=FrozenOrderedDict.of({
            "PYTHONPATH": pathsep.join(
                filter(
                    None,
                    (
                        str(Path(HYPOTHESIS_PLUGIN).parent),
                        context.environment.get("PYTHONPATH", ""),
                    ),
                )
            ),
            "HYPOTHESIS_STORAGE_DIRECTORY": str(context.logs / "hypothesis"),
        }),
        cwd=context.project.as_posix(),
    )


LANGUAGE: Final = Package(
    language="python",
    files=PYTHON_CODE,
    tools=tools,
    checks=checks,
    toolchain=toolchain,
    teaching=teaching,
    cores=profiles.core_settings,
    explore=blocking.step(exploration),
    formatter=Formatter(
        pin="RUFF",
        configs=FrozenList(PYPROJECT.as_posix()),
        format=formatted_text,
    ),
)
