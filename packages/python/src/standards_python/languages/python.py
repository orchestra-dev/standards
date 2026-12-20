from collections.abc import Iterable, Iterator
from dataclasses import replace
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
from typing import Final, Never, Unpack, assert_never, final

import std.effect
from checks.base import ast_grep
from checks.base.git_index import project_entries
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
    readable,
    readable_texts,
    ruled,
    text_of,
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
    MergedStreams,
    MutationPrecision,
    PerDefinition,
    Rule,
    Timing,
    Toolchain,
    Whole,
)
from checks.plan.end_to_end import STARTS_OWN_PROGRAM, started
from checks.plan.units import PerRule, nearest
from checks.plan.verdicts import FAILED, NOT_STARTED, exited, stopped
from checks.runtime import schemas
from checks.runtime.markup import decode_xml
from checks.runtime.package import Formatter, Package, Readers, Teaching
from checks.runtime.process import appended, kept, removed
from checks.runtime.runner import defer, log_of
from checks.runtime.temp import TMPDIR
from librarian.shell.infrastructure.python_sources import MissingTypeStubsError
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, Scope, collected, threaded
from std.files import (
    allocate_directory,
    read_bytes,
    write_bytes,
)
from std.record import record, stateful
from std.result import Err, Ok, Result, Steps, do, raised
from std.runtime import run
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.git_index import Entry, Snapshot
lazy from checks.base.modules import ModuleName
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.sides import Side
lazy from checks.plan.declaration import Context, Definition
lazy from checks.plan.tools import Tool
lazy from checks.plan.units import RuleFiles
lazy from checks.runtime.package import Project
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
    filter_generated,
    generated_sources,
    measured_scopes,
    module_metadata,
    mutation_observations,
    mutation_work,
    mutations_prepared,
    reused,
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
    checked,
    cli_main_judged,
    declared_exceptions,
    indexed,
    judge_sources,
    project_role,
    pyproject_at,
    pyproject_loaded,
    sourced,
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
    collection_calls,
    collection_returns,
    deterministic_tests,
    direct_io,
    enum_rules,
    failure_overlap,
    failure_probes,
    hook_bases,
    host_paths,
    immutability,
    module_sentinels,
    parameters,
    policy,
    private_imports,
    purity,
    pyproject,
    record_fields,
    record_variants,
    report_tables,
    runtime_mechanisms,
    shell_architecture,
    single_argument,
    specialise,
    string_dispatch,
    structure,
    structured_fields,
    suite_boundaries,
    symbol_rules,
    vendor_calls,
    vulture,
    web_literals,
)
from standards_python.rules.catalog import (
    ACQUIRE_IN_WITH,
    CLI_MAIN,
    DETERMINISTIC_TEST_RULE_IDS,
    DIRECT_IO,
    EFFECTS_ARE_COLLABORATORS,
    FAILURE_OVERLAP,
    GUARDED_VENDOR_CALLS,
    IMPORT_THE_NAME,
    NO_COLLECTIONS_MODULE,
    PYTHON_CODE,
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
from standards_python.rules.pyproject import Pyproject
from standards_python.rules.tool_config import (
    RUFF_EXCLUDED,
    RuffRun,
    basedpyright_config,
    ruff_config,
    ruff_stale,
)
from standards_python.rules.tool_output import (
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

DECODERS: Final[Decoders] = schemas.DECODERS | FrozenOrderedDict((
    schemas.declared(pyproject.PYPROJECT, decode=decode_pyproject),
))
HOME: Final = Path(str(files("standards_python")))
STANDARD_POLICY: Final = policies.Standard(
    configuration=replace(PYTHON, home=HOME.as_posix()),
    drift=python_drift,
    wanted=python_wanted,
    readers=Readers(
        parse=policy.parse,
        findings=policy.findings,
        suppressions=policy.suppressions,
    ),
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


@final
@record
class Sides:
    sources: FrozenList[PurePosixPath]
    tests: FrozenList[PurePosixPath]

    def files(self) -> FrozenList[PurePosixPath]:
        return FrozenList(
            sorted((*self.sources, *self.tests), key=PurePosixPath.as_posix)
        )

    def has(self, side: Side | None) -> bool:
        return side is None or bool(
            self.tests if side == "tests" else self.sources,
        )


def sides_of(context: Context) -> Sides:
    found = FrozenList(
        (side, entry.path)
        for entry in project_entries(context.snapshot)
        if (side := PYTHON_CODE.side(entry.path))
    )
    return Sides(
        sources=FrozenList(path for side, path in found if side == "sources"),
        tests=FrozenList(path for side, path in found if side == "tests"),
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
    return FrozenList(("uvx", "-q", f"ruff@{context.pins.RUFF}"))


class RuffExceptions(Enum):
    PROJECT = auto()
    DEFAULTS = auto()


def config_line(
    context: Context,
    *,
    shell: Iterable[PurePosixPath] = (),
    exceptions: RuffExceptions = RuffExceptions.PROJECT,
) -> Result[str, Malformed]:
    def configured_line(declared: Exceptions) -> str:
        entries = (
            declared.entries if exceptions is RuffExceptions.PROJECT else ()
        )
        return ruff_config(entries, shell=shell, skipped=declared.skipped)

    return declared_exceptions(context) >> configured_line


def standard_unless(context: Context, *, section: str) -> FrozenList[str]:
    if configured(context, section=section):
        return FrozenList()
    return FrozenList((STANDARD.as_posix(),))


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
        return FrozenList(("--preview",))
    shipped = standard_unless(context, section="[tool.ruff")
    return FrozenList(("--config", *shipped)) if shipped else FrozenList()


def ruff(
    context: Context,
    *,
    command: str,
    config: str,
    flags: Iterable[str],
) -> FrozenList[str]:
    return FrozenList((
        *ruff_of(context),
        command,
        *ruff_base(context),
        "--config",
        RUFF_EXCLUDED,
        "--config",
        config,
        *flags,
        ".",
    ))


def executed(context: Context, *, check: str, argv: Iterable[str]) -> int:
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
    *,
    mode: Formatting,
) -> std.effect.Steps[Verdict | None, Malformed]:
    texts = yield from read_sources(
        context.project, files=parameter_sources(context)
    )
    if mode is Formatting.CHECK:
        if found := FrozenList(parameters.findings(texts)):
            reported_edits = yield from threaded(
                partial(
                    told,
                    context,
                    check="format",
                    outcome=reported(found, status=1),
                )
            )
            return reported_edits
        return None
    changes = FrozenOrderedDict(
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
        flags=("--check",) if mode is Formatting.CHECK else (),
    )


@std.effect.do
def format_checked(
    context: Context,
    *,
    mode: Formatting,
) -> std.effect.Steps[Verdict, Malformed]:
    argv = yield from threaded(partial(format_arguments, context, mode=mode))
    match (yield from parameter_edits(context, mode=mode)):
        case None | Verdict(status=Passed()):
            pass
        case failure:
            return failure
    invoke = partial(executed, context, check="format", argv=argv)
    status = yield from threaded(invoke)
    if status or mode is Formatting.CHECK:
        return exited(status, missing=NO_UVX)
    match (yield from parameter_edits(context, mode=mode)):
        case None:
            return Verdict(status=Passed())
        case Verdict(status=Passed()):
            return exited((yield from threaded(invoke)), missing=NO_UVX)
        case failure:
            return failure


@std.effect.do
def formatted(
    context: Context,
    *,
    mode: Formatting,
) -> std.effect.Steps[Verdict, Never]:
    match (yield from format_checked(context, mode=mode).merged()):
        case Malformed() as error:
            failure = yield from threaded(
                partial(undecoded, context, check="format", error=error)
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
) -> Result[str, Malformed]:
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


def tool_output(context: Context, *, name: str) -> Result[str, Malformed]:
    match readable(context.logs, path=PurePosixPath(name)):
        case Err(error):
            return Err(error)
        case Ok(str() as text):
            return Ok(text)
        case _:
            return Err(Malformed(message=f"missing tool output {name}"))


def stale_ruff(
    context: Context,
    *,
    defaults: str,
    sources: OrderedSequence[PurePosixPath],
    policy: ApiPolicy,
) -> Outcome | Verdict:
    files = into(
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
    status = into(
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
    match stale_ruff_judged(context, sources=sources, policy=policy):
        case Ok(outcome):
            return outcome
        case failure:
            return undecoded(context, check="lint", error=failure.error)


@do
def stale_ruff_judged(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
    policy: ApiPolicy,
) -> Steps[Outcome, Malformed]:
    report = yield from ruff_violations(
        (yield from tool_output(context, name="ruff-findings.json")),
        root=context.project,
    )
    scoped = FrozenList(
        (
            yield from scoped_findings(
                context, report, policy=policy, probe=Probe.UNEXCEPTED
            )
        )
    )
    owned = yield from ownership_findings(
        context, found=FrozenList(map(ruff_finding, scoped))
    )
    remaining = FrozenOrderedSet(owned)
    listing = yield from tool_output(context, name="ruff-files")
    ran = RuffRun(
        scanned=FrozenList(ruff_scanned(listing, root=context.project)),
        report=Ok(
            FrozenList(
                item for item in scoped if ruff_finding(item) in remaining
            )
        ),
    )
    exceptions = yield from exceptions_at(context.project)
    outcome = yield from ruff_stale(ran, tracked=sources, exceptions=exceptions)
    return outcome


@final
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
    shell = purity.effect_paths(loaded, paths=FrozenList(sources))
    excepted = yield from config_line(context, shell=shell)
    defaults = yield from config_line(
        context, shell=shell, exceptions=RuffExceptions.DEFAULTS
    )
    return LintConfigs(
        excepted=excepted,
        defaults=defaults,
        policy=ApiPolicy(
            role=role,
            shell=FrozenOrderedSet(shell),
            interfaces=loaded.tools.interfaces,
        ),
    )


def ruff_stale_of(
    context: Context,
    *,
    configs: LintConfigs,
    sources: OrderedSequence[PurePosixPath],
) -> Outcome | Verdict:
    if configs.defaults == configs.excepted:
        return Outcome()
    return stale_ruff(
        context,
        defaults=configs.defaults,
        sources=sources,
        policy=configs.policy,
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
    paths = FrozenList(
        entry.path for entry in project_entries(context.snapshot)
    )
    candidates = FrozenList(path for path in paths if PYTHON_CODE.holds(path))
    sources = (
        (yield from readable_texts(context.project, paths=candidates))
        if ownership is ImportOwnership.ENFORCE
        else FrozenOrderedDict[PurePosixPath, str]()
    )
    return private_imports.private_imports(
        FrozenList(found), paths=paths, sources=sources
    )


def lint_report(
    context: Context,
    *,
    status: int,
    policy: ApiPolicy,
) -> Outcome | Verdict:
    match tool_output(context, name="ruff.json") >> partial(
        ruff_violations, root=context.project
    ):
        case Ok(found):
            pass
        case failure:
            return undecoded(context, check="lint", error=failure.error)
    match scoped_findings(context, found, policy=policy, probe=Probe.ACTIVE):
        case Ok(scoped):
            pass
        case failure:
            return undecoded(context, check="lint", error=failure.error)
    match ownership_findings(
        context,
        found=FrozenList(map(ruff_finding, scoped)),
        ownership=ImportOwnership.ENFORCE,
    ):
        case Ok(remaining):
            pass
        case failure:
            return undecoded(context, check="lint", error=failure.error)
    cleared = status == 1 and found and not remaining
    return Outcome(
        findings=remaining,
        status=0 if cleared else max(status, int(bool(remaining))),
    )


def lint_judged(
    context: Context,
    *,
    configs: LintConfigs,
    sources: OrderedSequence[PurePosixPath],
    status: int,
) -> Outcome | Verdict:
    match lint_report(context, status=status, policy=configs.policy):
        case Verdict() as verdict:
            return verdict
        case found:
            pass
    match ruff_stale_of(context, configs=configs, sources=sources):
        case Verdict() as verdict:
            return verdict
        case stale:
            return lint_outcome(
                found.findings, status=found.status, stale=stale
            )


def relinted(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
) -> Verdict:
    match lint_configs(context, sources=sources):
        case Ok(configs):
            pass
        case failure:
            return undecoded(context, check="lint", error=failure.error)
    status = into(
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
    match lint_report(context, status=status, policy=configs.policy):
        case Verdict() as verdict:
            return verdict
        case found:
            return told(
                context,
                check="lint",
                outcome=reported(found.findings, status=found.status),
            )


def linted(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
) -> Verdict:
    match lint_configs(context, sources=sources):
        case Ok(configs):
            pass
        case failure:
            return undecoded(context, check="lint", error=failure.error)
    excepted = configs.excepted
    status = into(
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
    match lint_judged(context, configs=configs, sources=sources, status=status):
        case Verdict() as verdict:
            return verdict
        case outcome:
            return told(context, check="lint", outcome=outcome)


@do
def types_config(context: Context) -> Steps[Path, Malformed]:
    if configured(context, section="[tool.basedpyright]"):
        return Path(PYPROJECT)
    root = context.project
    rendered = yield from basedpyright_config(
        STANDARD,
        pyproject=decode_pyproject(text_of(STANDARD)),
        extra_paths=(root / "src", root),
    )
    kept(
        context.logs / "pyrightconfig.json",
        text=f"{rendered}\n".encode(),
        mode="wb",
    )
    return context.logs


def type_report(context: Context) -> Result[FrozenList[Finding], Malformed]:
    return tool_output(context, name="basedpyright.json") >> partial(
        type_findings, root=context.project
    )


def type_checked(
    context: Context,
    *,
    check: str,
    prefix: str,
    files: OrderedSequence[PurePosixPath],
    interpreter: str | None = None,
) -> int | Verdict:
    match types_config(context):
        case Ok(config):
            pass
        case failure:
            return undecoded(context, check=check, error=failure.error)
    python = (
        interpreter
        if interpreter is not None
        else type_interpreter(context, check=check, prefix=prefix)
    )
    match python:
        case Verdict():
            return python
        case str():
            pass
        case _:
            assert_never(python)
    status = into(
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


def type_interpreter(
    context: Context,
    *,
    check: str,
    prefix: str,
) -> str | Verdict:
    environment = f"{prefix}environment"
    probe = into(
        context,
        check=check,
        name=environment,
        argv=("uv", "run", "--frozen", "-q", "python", "-c", ENVIRONMENT),
    )
    if probe == NOT_STARTED:
        return NO_UV
    if probe:
        return FAILED
    match tool_output(context, name=environment):
        case Ok(interpreter):
            return interpreter.strip()
        case failure:
            return undecoded(context, check=check, error=failure.error)


def typed(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> Verdict:
    match type_checked(context, check="types", prefix="", files=files):
        case Verdict() as verdict:
            return verdict
        case status:
            pass
    match type_report(context):
        case Ok(found):
            return told(
                context,
                check="types",
                outcome=reported(found, status=status),
            )
        case failure:
            return undecoded(context, check="types", error=failure.error)


def types(
    context: Context,
    *,
    environment: ImportEnvironment,
    files: OrderedSequence[PurePosixPath],
) -> Check:
    return Check(
        name="types",
        run=Whole(run=partial(defer(typed), files=files))
        if environment is ImportEnvironment.LOCKED
        else NO_LOCK,
        checkers=checkers_of(typed),
        units=units.TYPES,
        tools=FrozenList(("BASEDPYRIGHT",)),
        options=CheckOptions(toolchain=Toolchain.PINNED),
        shipped=standard_unless(context, section="[tool.basedpyright]"),
    )


def mapped_report(tree: PythonTree, report: Path) -> bytes | None:
    contents = raised(run(read_regular(report), core_limit=1))
    if contents is None:
        return None
    mapped = tree.reported(contents)
    if mapped != contents:
        _ = raised(run(write_bytes(report, mapped), core_limit=1))
    return mapped


def failed_tests(
    context: Context,
    *,
    check: str,
    contents: bytes | None,
) -> Verdict:
    if contents is None:
        return Verdict(status=Failed())
    match decode_xml(contents.decode(errors="replace")):
        case Ok(decoded):
            return Verdict(
                status=Failed(),
                findings=FrozenList(failures(context.project, report=decoded)),
            )
        case failure:
            return undecoded(context, check=check, error=failure.error)


def recorder(tree: PythonTree) -> int:
    return tree.called((tree.python, "-c", FINDS_RECORDER)).status


def basetemp(tree: PythonTree, *, check: str) -> FrozenList[str]:
    match tree.run.environment.get(TMPDIR):
        case None:
            return FrozenList()
        case temp:
            folder = raised(
                run(
                    allocate_directory(prefix=f"{check}.", inside=temp),
                    core_limit=1,
                )
            )
            return FrozenList((f"--basetemp={folder}",))


@final
@record
class Unfound:
    failed: Verdict


def pytested(
    tree: PythonTree,
    *,
    check: str,
    arguments: Iterable[str],
) -> Verdict | Unfound | None:
    context = tree.context
    report = context.logs / f"{check}.xml"
    _ = run(
        threaded(partial(report.unlink, missing_ok=True)), core_limit=1
    ).value
    flags = (
        *arguments,
        *basetemp(tree, check=check),
        f"--junitxml={report.as_posix()}",
        "-o",
        "junit_family=xunit1",
    )
    status = (
        recording_run(tree, arguments=flags, log=log_of(context, name=check))
        if recorder(tree) == 0
        else tree.pytest(flags, log=log_of(context, name=check)).status
    )
    contents = mapped_report(tree, report)
    match status:
        case 0:
            return None
        case status if status == NOT_STARTED:
            return failed_start()
        case status if status == USAGE_ERROR:
            return Unfound(
                failed=failed_tests(context, check=check, contents=contents)
            )
        case _:
            return failed_tests(context, check=check, contents=contents)


def uncollected(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
) -> FrozenList[str] | Verdict:
    files = FrozenOrderedSet(map(test_file, selected))
    done = tree.pytest((*RELEASE, "--collect-only", *files))
    match done.status:
        case 0 | 5:
            listed = done.stdout.decode(errors="replace")
            return FrozenList(uncollected_ids(selected, listed=listed))
        case status if status == NOT_STARTED:
            return failed_start()
        case _:
            return FrozenList()


def pytest_verdict(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
) -> Verdict | Unfound:
    failed = pytested(
        tree,
        check="test",
        arguments=(*RELEASE, *selected),
    )
    return failed if failed is not None else Verdict(status=Passed())


def unrun_of(ran: Verdict, *, missing: OrderedSequence[str]) -> Verdict:
    return replace(
        ran,
        unrun=FrozenOrderedDict((
            *ran.unrun.items(),
            *(
                (test, Reason(text=f"pytest collects no test {test}"))
                for test in missing
            ),
        )),
    )


def judged(ran: Verdict | Unfound) -> Verdict:
    match ran:
        case Unfound(failed=failed):
            return failed
        case Verdict() as verdict:
            return verdict
        case _:
            assert_never(ran)


def collected_run(
    tree: PythonTree,
    *,
    selected: OrderedSequence[str],
    failed: Verdict,
) -> Verdict:
    match uncollected(tree, selected=selected):
        case Verdict() as verdict:
            return verdict
        case lost:
            pass
    if not lost:
        return failed
    kept = FrozenList(test for test in selected if test not in lost)
    ran = (
        judged(pytest_verdict(tree, selected=kept))
        if kept
        else Verdict(status=Passed())
    )
    return unrun_of(ran, missing=lost)


def tested(context: Context, *, selected: Iterable[str]) -> Verdict:
    with opened(context) as found:
        match found:
            case Verdict() as verdict:
                return verdict
            case tree:
                return tested_in(tree, selected=selected)


def tested_in(tree: PythonTree, *, selected: Iterable[str]) -> Verdict:
    tests = FrozenList(selected)
    files = FrozenOrderedSet(test_file(test) for test in tests)
    regular_files = run(
        collected(regular(tree.project / file) for file in files),
        core_limit=1,
    ).value
    present = FrozenOrderedSet(compress(files, regular_files))
    missing = FrozenList(
        test for test in tests if test_file(test) not in present
    )
    runnable = FrozenList(test for test in tests if test not in missing)
    if missing and not runnable:
        return unrun_of(Verdict(status=Passed()), missing=missing)
    return unrun_of(
        judged_run(tree, selected=runnable),
        missing=missing,
    )


def judged_run(tree: PythonTree, *, selected: OrderedSequence[str]) -> Verdict:
    match first := pytest_verdict(tree, selected=selected):
        case Unfound(failed=failed):
            return collected_run(tree, selected=selected, failed=failed)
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
        return FrozenList((
            Check(name="test", run=NO_LOCK, checkers=checkers_of(tested)),
        ))
    return FrozenList((
        Check(
            name="test",
            run=defer(tested),
            checkers=checkers_of(tested),
            units=units.TESTS,
            tools=tool_pins(context.project),
            shipped=TEST_PLUGINS,
            options=CheckOptions(toolchain=Toolchain.PINNED),
        ),
    ))


def mutation_verdict(
    context: Context,
    *,
    scores: OrderedSequence[FunctionScore],
) -> Verdict:
    return replace(
        told(
            context,
            check="mutation",
            outcome=mutmut_outcome(FrozenList(scores)),
        ),
        passed=FrozenOrderedSet(passing_functions(scores)),
        owned=FrozenOrderedDict(function_findings(scores)),
    )


def shell_only(
    context: Context,
    *,
    sources: OrderedSequence[PurePosixPath],
) -> Result[FrozenList[PurePosixPath], Malformed]:
    def shell_sources(
        cores: OrderedSequence[ModuleName],
    ) -> Iterator[PurePosixPath]:
        return (path for path in sources if purity.in_shell(path, cores=cores))

    return (
        pyproject_loaded(context.project)
        >> purity.core_modules
        >> shell_sources
        >> FrozenList[PurePosixPath]
    )


def mutated(
    context: Context,
    *,
    shell: Iterable[PurePosixPath],
    definitions: Iterable[Definition],
) -> Verdict:
    selected = FrozenList(definitions)
    patterns = mutant_patterns(selected)
    if not patterns:
        return Verdict(status=Passed())
    unmutated = FrozenList(escape(path.as_posix()) for path in shell)
    with opened(context) as found:
        match found:
            case Verdict() as verdict:
                return verdict
            case tree:
                return mutated_in(
                    tree,
                    definitions=selected,
                    patterns=patterns,
                    unmutated=unmutated,
                )


def mutation_command(
    tree: PythonTree,
    argv: Iterable[str],
    *,
    log: Path,
    env: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> int:
    done = tree.called(
        argv,
        paths=(Path(PREPARE).parent,),
        env=FrozenOrderedDict.of(env)
        | FrozenOrderedDict.of({
            MUTATION_WORKSPACE: str(tree.context.logs / "mutants")
        }),
        streams=MergedStreams(),
    )
    kept(log, text=done.stdout)
    return done.status


def mutation_prefix(tree: PythonTree) -> FrozenList[str]:
    return FrozenList((tree.python, str(tree.source(Path(MUTMUT_RUNNER)))))


def mutated_in(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    patterns: OrderedSequence[str],
    unmutated: OrderedSequence[str],
) -> Verdict:
    context = tree.context
    probe = mutation_command(
        tree, (tree.python, "-c", FORK), log=log_of(context, name="mutation")
    )
    stop = stopped(probe, missing=failed_start(), failure=NO_FORK)
    if stop is not None:
        return stop

    def prepared(_: None) -> Result[MutationWork | Verdict | None, Malformed]:
        return prepare_mutations(
            tree, definitions=definitions, unmutated=unmutated
        )

    match run_mutants(tree) >> prepared:
        case Ok(preparation):
            pass
        case failure:
            return undecoded(context, check="mutation", error=failure.error)
    match preparation:
        case Verdict() as verdict:
            return verdict
        case work:
            pass
    if work is not None and not work.selected:
        return score_mutants(tree, definitions=definitions, work=work)
    trial = tried_mutants(
        tree,
        patterns=patterns,
        work=work,
        unmutated=unmutated,
    )
    return mutants_judged(tree, definitions=definitions, trial=trial)


@final
@stateful
class MutationTrial:
    status: int
    work: MutationWork | None
    killers: Path | None
    unmutated: FrozenList[str]


def tried_mutants(
    tree: PythonTree,
    *,
    patterns: OrderedSequence[str],
    work: MutationWork | None,
    unmutated: OrderedSequence[str],
) -> MutationTrial:
    context = tree.context
    run_log = context.logs / "mutmut-run"
    cleared = threaded(partial(run_log.unlink, missing_ok=True))
    killers = (
        raised(
            run(
                cleared
                >> allocate_directory(
                    prefix="mutmut-killers.", inside=context.logs
                )
                >> canonical,
                core_limit=1,
            )
        )
        if work is not None
        else run(cleared, core_limit=1).value
    )
    status = mutation_command(
        tree,
        (
            *mutation_prefix(tree),
            *mutmut_run(
                unmutated,
                patterns=work.selected if work is not None else patterns,
                jobs=context.jobs,
                plugin=str(tree.source(Path(KILLERS)))
                if killers is not None
                else None,
                coverage=mutation_coverage(
                    work,
                    path=killers / "coverage.json",
                    context=context,
                    unmutated=unmutated,
                )
                if work is not None and killers is not None
                else None,
            ),
        ),
        log=run_log,
        env=FrozenOrderedDict[str, str](((KILLERS_DIR, str(killers)),))
        if killers is not None
        else FrozenOrderedDict(),
    )
    return MutationTrial(
        status=status,
        work=work,
        killers=killers,
        unmutated=FrozenList(unmutated),
    )


@do
def prepare_mutations(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    unmutated: OrderedSequence[str],
) -> Steps[MutationWork | Verdict | None, Malformed]:
    context = tree.context
    plan_mutations = context.plan_mutations
    if plan_mutations is None:
        return None
    if not mutations_prepared(context.logs):
        status = mutation_command(
            tree,
            (
                tree.python,
                str(tree.source(Path(PREPARE))),
                str(context.jobs),
                *unmutated,
            ),
            log=log_of(context, name="mutation"),
        )
        if status:
            return FAILED
        rejected = types_filtered(tree)
        if rejected is not None:
            version = context.logs / MUTMUT_VERSION
            _ = run(
                threaded(partial(version.unlink, missing_ok=True)), core_limit=1
            ).value
            return rejected

    def prepared() -> Result[MutationWork | Verdict, Malformed]:
        return ready_mutations(
            tree,
            definitions=definitions,
            plan_mutations=plan_mutations,
            unmutated=unmutated,
        )

    work = yield from prepared()
    if not needs_coverage_discovery(work):
        return work
    status = mutation_command(
        tree,
        (
            *mutation_prefix(tree),
            *mutmut_run(
                unmutated,
                patterns=(),
                jobs=context.jobs,
                coverage=coverage_discovery(
                    context,
                    path=context.logs / "coverage-discovery.json",
                    unmutated=unmutated,
                ),
            ),
        ),
        log=log_of(context, name="mutation"),
    )
    if status:
        return FAILED
    discovered = yield from prepared()
    return (
        FAILED
        if isinstance(discovered, MutationWork)
        and discovered.membership is MembershipStatus.PENDING
        else discovered
    )


def types_filtered(tree: PythonTree) -> Verdict | None:
    context = tree.context
    sources = generated_sources(context.logs)
    if not sources:
        return None
    match type_checked(
        replace(context, project=tree.project),
        check="mutation",
        prefix="mutants-",
        files=FrozenList(
            PurePosixPath(context.logs / source) for source in sources
        ),
        interpreter=tree.python,
    ):
        case Verdict() as verdict:
            return verdict
        case _:
            pass
    match tool_output(context, name="mutants-basedpyright.json") >> partial(
        type_findings, root=context.logs
    ):
        case Ok(findings):
            pass
        case failure:
            return undecoded(context, check="mutation", error=failure.error)
    match filter_generated(context.logs, findings=findings):
        case Ok(count):
            pass
        case failure:
            return undecoded(context, check="mutation", error=failure.error)
    kept(
        log_of(context, name="mutation"),
        text=f"{count.text()}\n".encode(),
    )
    return None


def needs_coverage_discovery(work: MutationWork | Verdict) -> bool:
    return (
        isinstance(work, MutationWork)
        and work.coverage_provider is CoverageProvider.EXTERNAL
        and work.membership is MembershipStatus.PENDING
        and work.plan.recorded is None
        and bool(work.selected or work.plan.kept)
    )


@do
def ready_mutations(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    plan_mutations: PlanMutations,
    unmutated: OrderedSequence[str],
) -> Steps[MutationWork | Verdict, Malformed]:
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

    def rejected(
        failure: Malformed | MutationDecodeFailure,
    ) -> Result[Verdict, Malformed]:
        match failure:
            case MutationDecodeFailure(error=error):
                return Ok(undecoded(context, check="mutation", error=error))
            case _:
                return Err(failure)

    match (
        yield from (
            mutation_work(
                context.logs,
                definitions=definitions,
                plan_mutations=plan_mutations,
                coverage=CoverageMembership(
                    native=FrozenOrderedDict(effective)
                    if effective is not None
                    else None,
                    recorded=FrozenOrderedDict(recorded)
                    if recorded is not None
                    else None,
                ),
                execution=execution,
            )
            | rejected
        )
    ):
        case Verdict() as verdict:
            return verdict
        case work:
            pass
    if (
        work.coverage_provider is CoverageProvider.EXTERNAL
        and work.membership is MembershipStatus.PENDING
    ):
        witness = recorded_coverage(context, work.candidates)
        return replace(work, plan=replace(work.plan, recorded=witness))
    return work


def mutant_inputs(context: Context) -> str | None:
    if context.plan_mutations is None or not (
        snapshot := coverage_context_stamp(context)
    ):
        return None
    digest = sha256(snapshot.encode())
    scripts = (PREPARE, MUTMUT_RUNNER, *FILTERS, __file__)
    contents = raised(
        run(collected(read_bytes(script) for script in scripts), core_limit=1)
    )
    for content in contents:
        digest.update(sha256(content).digest())
    return digest.hexdigest()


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


def reset_mutants(
    project: Path,
    *,
    inputs: str | None,
) -> Effect[None, OSError]:
    folder = project / "mutants"
    removed_folder = threaded(partial(removed, folder))
    fresh = removed_folder >> threaded(folder.mkdir, catching=OSError)
    return (
        fresh >> write_bytes(project / MUTANT_INPUTS, inputs.encode())
        if inputs is not None
        else fresh
    )


@do
def run_mutants(tree: PythonTree) -> Steps[None, Malformed]:
    context = tree.context
    project = context.logs
    inputs = mutant_inputs(context)
    previous = yield from readable(project, path=MUTANTS_RUN)
    run_stamp = inputs if inputs is not None else str(context.logs)
    if previous == run_stamp:
        return None
    marker = write_bytes(project / MUTANTS_RUN, run_stamp.encode())
    reusable = yield from reusable_generation(project, inputs=inputs)
    work = (
        marker if reusable else reset_mutants(project, inputs=inputs) >> marker
    )
    _ = raised(run(work, core_limit=1))
    return None


def mutants_judged(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    trial: MutationTrial,
) -> Verdict:
    context = tree.context
    told_run = raised(
        run(read_bytes(context.logs / "mutmut-run"), core_limit=1)
    )
    kept(log_of(context, name="mutation"), text=told_run)
    if NOTHING_MATCHES in told_run and trial.work is None:
        return Verdict(status=Passed())
    if trial.status:
        return FAILED
    return score_mutants(
        tree, definitions=definitions, work=trial.work, trial=trial
    )


@do
def observed_work(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    trial: MutationTrial,
) -> Steps[MutationWork | None, Malformed]:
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


def score_mutants(
    tree: PythonTree,
    *,
    definitions: OrderedSequence[Definition],
    work: MutationWork | None,
    trial: MutationTrial | None = None,
) -> Verdict:
    context = tree.context
    modules = FrozenOrderedSet(each.path for each in definitions)
    match module_metadata(context.logs, modules=modules):
        case Ok(found):
            metadata = reused(found, work=work)
        case failure:
            return undecoded(context, check="mutation", error=failure.error)
    ran = MutmutRun(metadata=FrozenOrderedDict.of(metadata))
    match judge_mutmut(ran, definitions=definitions):
        case Ok(scores):
            pass
        case failure:
            return undecoded(context, check="mutation", error=failure.error)
    if trial is not None and work is not None and trial.killers is not None:
        match observed_work(tree, definitions=definitions, trial=trial):
            case Ok(observed):
                if observed is not None:
                    observed.plan.observe(
                        mutation_observations(
                            ran,
                            definitions=definitions,
                            selected=FrozenOrderedSet(work.selected),
                            killers=trial.killers,
                        )
                    )
            case failure:
                return undecoded(context, check="mutation", error=failure.error)
    return replace(
        mutation_verdict(context, scores=scores),
        duration_by_scope=FrozenOrderedDict(
            measured_scopes(scores, run=ran, work=work)
        ),
        unrun=FrozenOrderedDict(
            (each.definition.scope, Reason(text=unfinished.text()))
            for each in scores
            if (unfinished := next(iter(each.unjudged()), None)) is not None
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
        return FrozenList((
            Check(name="mutation", run=NO_LOCK, checkers=checkers_of(mutated)),
        ))
    match shell_only(context, sources=sources):
        case Ok(shell):
            pass
        case failure:
            failed = Verdict(
                status=Failed(reason=Reason(text=failure.error.message))
            )
            return FrozenList((
                Check(
                    name="mutation", run=failed, checkers=checkers_of(mutated)
                ),
            ))
    return FrozenList((
        Check(
            name="mutation",
            run=PerDefinition(
                run=partial(defer(mutated), shell=shell),
                mutation_selection=MutationPrecision.EXACT,
            ),
            checkers=checkers_of(mutated),
            shipped=TEST_PLUGINS,
            units=units.mutation(
                FrozenList(path for path in sources if path not in shell),
            ),
            tools=tool_pins(context.project),
            options=CheckOptions(
                jobs=JobAllocation.SHARED,
                timing=Timing.REPORT,
                toolchain=Toolchain.PINNED,
            ),
        ),
    ))


STANDARD_MODULES: Final = FrozenList(sorted(stdlib_module_names))


@std.effect.do
def guarded_calls(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Outcome, Malformed]:
    root = context.project
    manifest = yield from sourced_pyproject(context)
    exceptions = yield from threaded(partial(declared_exceptions, context))
    sources = yield from threaded(partial(readable_texts, root, paths=files))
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
    return FrozenList((
        scanning.Scan(
            config=HOME / RULES_CONFIG,
            files=FrozenOrderedSet(files),
            item_matching=scanning.ItemMatching.UNNAMED,
        ),
        scanning.Scan(
            config=HOME / RULES_CORE_CONFIG,
            files=FrozenOrderedSet(purity.core_paths(declared, paths=files)),
            item_matching=scanning.ItemMatching.UNNAMED,
        ),
    ))


def scanned(
    context: Context,
    *,
    files: Iterable[PurePosixPath],
    selected: Iterable[str],
) -> Verdict:
    match pyproject_loaded(context.project):
        case Ok(project):
            pass
        case failure:
            return undecoded(context, check="rules", error=failure.error)
    match project_role(context, part=project):
        case Ok(project_kind):
            pass
        case failure:
            return undecoded(context, check="rules", error=failure.error)
    chosen = FrozenList(scanning.picked(files, selected=selected))
    scans = scanning.with_project(
        context,
        scans=rule_scans(chosen, declared=project),
    )
    match scans:
        case Verdict() as verdict:
            return verdict
        case _:
            pass
    report = scanning.ast_grep_report(context, scans=scans)
    match report:
        case Verdict() as verdict:
            return verdict
        case _:
            pass
    return ruled(
        context,
        check="rules",
        judge=partial(
            banned_judged,
            context,
            report=report,
            files=chosen,
            owned=FrozenOrderedSet(map(package_of, files)),
            policy=banned.RuleScope(
                unchecked=FrozenList(
                    FrozenOrderedSet(files) - FrozenOrderedSet(chosen)
                ),
                role=project_kind,
                interfaces=project.tools.interfaces,
                shell=FrozenOrderedSet(
                    purity.shell_paths(project, paths=chosen)
                ),
            ),
        ),
    )


@std.effect.do
def rewrite_sources(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Verdict | Malformed]:
    project = yield from threaded(partial(pyproject_loaded, context.project))
    exceptions = yield from threaded(partial(declared_exceptions, context))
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
            failure = yield from threaded(
                partial(undecoded, context, check="rules", error=error)
            )
            return failure
        case verdict:
            return verdict


def python_rule_paths(
    *,
    shipped: RuleFiles,
) -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict.of(shipped()) | FrozenOrderedDict.of({
        ACQUIRE_IN_WITH: PurePosixPath(HOME) / "rules/direct_io.py",
        EFFECTS_ARE_COLLABORATORS: PurePosixPath(HOME) / "rules/direct_io.py",
        STARTS_OWN_PROGRAM: PurePosixPath(HOME) / "rules/suite_boundaries.py",
        DIRECT_IO: PurePosixPath(HOME) / "rules/direct_io.py",
        IMPORT_THE_NAME: PurePosixPath(HOME) / "rules/module_reach.py",
        NO_COLLECTIONS_MODULE: PurePosixPath(HOME)
        / "rules/collections_imports.py",
        **FrozenOrderedDict(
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
    shadowed = FrozenList(hook_bases.shadowed(files))
    return replace(
        check,
        units=replace(
            check.units,
            grain=replace(
                rule_grain,
                arguments=FrozenOrderedDict(
                    (rule, shadowed) for rule in hook_bases.FRAMEWORK_RULES
                ),
                rules=partial(python_rule_paths, shipped=rule_grain.rules),
            ),
        ),
        fix=Whole(run=partial(rules_rewritten, files=files)),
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
    rule_exceptions = yield from declared_exceptions(context)
    sources = yield from readable_texts(context.project, paths=files)
    named = FrozenOrderedSet(
        ast_grep.named_files(files, exceptions=rule_exceptions)
    )
    matches = yield from ast_grep.located(
        report,
        items=FrozenList(
            sources_items(
                FrozenOrderedDict(
                    (path, text)
                    for path, text in sources.items()
                    if path in named
                ),
            )
        ),
        records=schemas.known(DECODERS, wanted=ast_grep.wanted(report)),
    )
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
    chosen = without_duplicate_loop_findings(
        candidates,
        sources=sources,
        index=partial(indexed, root=context.project),
    )
    return banned.run(
        FrozenList(
            import_matches(
                chosen, sources=sources, interfaces=policy.interfaces
            )
        ),
        sources=sources,
        exceptions=rule_exceptions,
        standard=FrozenList((*STANDARD_MODULES, *owned)),
        scope=policy,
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
    return symbol_rules.run(
        root.absolute(),
        sources=sources,
        exceptions=exceptions,
        index=partial(indexed, root=root),
        decorators=manifest.tools.record_decorators,
    )


@std.effect.do
def overlaps_checked(
    context: Context,
    *,
    prepared: OrderedMapping[PurePosixPath, failure_probes.Overlay],
) -> std.effect.Steps[FrozenList[failure_overlap.Candidate], Malformed, Scope]:
    config = yield from threaded(partial(types_config, context))
    path = (
        context.project / config
        if config == Path(PYPROJECT)
        else config / "pyrightconfig.json"
    )
    name = "failure-overlap-environment"
    status = yield from threaded(
        partial(
            into,
            context,
            check=FAILURE_OVERLAP,
            name=name,
            argv=("uv", "run", "--frozen", "-q", "python", "-c", ENVIRONMENT),
        )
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
            reported=FrozenOrderedDict(
                (PurePosixPath(file.relative_to(root)), diagnostics)
                for file, diagnostics in diagnostics_by_file.items()
            ),
        )

    interpreter = yield from threaded(partial(tool_output, context, name=name))
    reported = yield from analyze_overlays(
        context,
        pythonpath=interpreter.strip(),
        config=path.as_posix(),
        overlays=FrozenOrderedDict(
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
    excepted = yield from threaded(partial(declared_exceptions, context))
    root = context.project.absolute()
    sources = yield from threaded(partial(readable_texts, root, paths=files))

    def overlays() -> OrderedMapping[PurePosixPath, failure_probes.Overlay]:
        candidates = FrozenList(
            failure_overlap.candidates(
                sources, index=partial(indexed, root=root)
            )
        )
        return failure_probes.overlays(sources=sources, candidates=candidates)

    prepared = yield from threaded(overlays, catching=MissingTypeStubsError)
    confirmed = (
        (yield from overlaps_checked(context, prepared=prepared))
        if prepared
        else FrozenList[failure_overlap.Candidate]()
    )
    return failure_overlap.outcome(
        confirmed,
        paths=FrozenList(sources),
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
    exceptions = yield from declared_exceptions(context)
    sources = yield from readable_texts(context.project, paths=files)
    return bool_rules.run(
        root,
        sources=sources,
        shell=FrozenOrderedSet(purity.shell_paths(manifest, paths=files)),
        exceptions=exceptions,
        index=partial(indexed, root=root),
    )


@std.effect.do
def dependency_folders(
    context: Context,
    *,
    taken: Snapshot,
    manifest: Pyproject,
) -> std.effect.Steps[FrozenList[PurePosixPath], Malformed]:
    root = yield from canonical(taken.root)
    paths = yield from dependencies(context, own=manifest)
    resolved = yield from collected(map(canonical, paths))
    return FrozenList(
        PurePosixPath(place.relative_to(root))
        for place in resolved
        if place.is_relative_to(root)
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
        member = members.get(place)
        declared = (
            Ok(member)
            if member is not None
            else (yield from threaded(partial(pyproject_at, place)))
        )
        return dependent, dependent_use(
            declared,
            dependent=dependent,
            folder=folder,
            name=name,
        )

    uses = yield from collected(
        map(use_at, manifest_folders(taken, folder=folder))
    )
    return FrozenList(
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
    return FrozenList((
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
    ))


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
    return FrozenList(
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
    excepted = yield from threaded(partial(exceptions_at, cwd))
    paired = pairs_tests(side, entries=excepted.entries, paths=files)
    caller_paths = yield from callers(context, side=side)
    test_paths = (yield from callers(context, side="tests")) if paired else None
    manifest = yield from threaded(partial(pyproject_loaded, cwd))
    sources = yield from threaded(
        partial(
            readable_texts,
            cwd,
            paths=(*files, *caller_paths, *(test_paths or ())),
        )
    )
    reach = unused.Reach(
        callers=caller_paths,
        tests=test_paths,
        loaded=unused.loaded_names(
            manifest,
            paths=files,
            sources=sources,
        ),
    )
    return unused.swept(
        side,
        paths=files,
        reach=reach,
        sources=sources,
        excepted=excepted,
    )


def rules(context: Context) -> FrozenOrderedDict[str, Rule[SourceJudge]]:
    return FrozenOrderedDict.of({
        "immutability": Rule[SourceJudge](
            judge=partial(
                judge_sources(sourced),
                judge=partial(
                    immutability.run,
                    index=partial(indexed, root=context.project),
                ),
            ),
            units=units.SYMBOL_RULES,
        ),
        "symbol-rules": Rule[SourceJudge](
            judge=judge_sources(symbol_rules_judged), units=units.SYMBOL_RULES
        ),
        FAILURE_OVERLAP: Rule[SourceJudge](
            judge=failure_overlap_judged,
            units=units.FAILURE_OVERLAP,
            tools=FrozenList(("BASEDPYRIGHT",)),
        ),
        "bool-rules": Rule[SourceJudge](
            judge=judge_sources(bool_rules_judged), units=units.BOOLEAN_RULES
        ),
        "purity": Rule[SourceJudge](judge=pure, units=units.purity(context)),
        "structure": Rule[SourceJudge](
            judge=partial(judge_sources(sourced), judge=structure.run),
            units=units.SOURCED,
        ),
        GUARDED_VENDOR_CALLS: Rule[SourceJudge](
            judge=guarded_calls,
            units=units.guarded(context),
        ),
        CLI_MAIN: Rule[SourceJudge](
            judge=judge_sources(cli_main_judged), units=units.CLI_MAIN
        ),
        "unused": Rule[SourceJudge](
            judge=partial(vultured, side="sources"),
            units=units.UNUSED,
            side="sources",
            tools=FrozenList(("VULTURE",)),
        ),
        "unused-tests": Rule[SourceJudge](
            judge=partial(vultured, side="tests"),
            units=units.UNUSED,
            side="tests",
            tools=FrozenList(("VULTURE",)),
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
    )


@do
def shell_import_findings(context: Context) -> Steps[Outcome, Malformed]:
    manifest = yield from pyproject_loaded(context.project)
    sources = yield from readable_texts(
        context.project, paths=sides_of(context).sources
    )
    return shell_architecture.inspect_shell(manifest, sources=sources)


def imports_checked(context: Context, *, argv: OrderedSequence[str]) -> Verdict:
    status = appended(
        context,
        argv=argv,
        log=log_of(context, name="imports"),
        env=FrozenOrderedDict(
            (str(pin), version)
            for pin, version in context.pins.versions().items()
        ),
    )
    match shell_import_findings(context):
        case Ok(outcome) if outcome.status:
            return told(context, check="imports", outcome=outcome)
        case Ok():
            return exited(
                status,
                missing=NO_UV if next(iter(argv), None) == "uv" else NO_UVX,
            )
        case failure:
            return undecoded(context, check="imports", error=failure.error)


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
    staged = (
        isinstance(parsed, Ok)
        and shell_architecture.shell_root(parsed.value) is not None
    )
    step = partial(defer(imports_checked), argv=argv)
    return FrozenList((
        Check(
            name="imports",
            run=Whole(run=step) if staged else Command(argv=argv),
            checkers=checkers_of(step) if staged else checkers_of(imports),
            units=units.IMPORTS,
            tools=FrozenList(("IMPORT_LINTER",)),
            options=CheckOptions(
                toolchain=Toolchain.PINNED
                if environment is ImportEnvironment.LOCKED
                else Toolchain.SYSTEM
            ),
        ),
    ))


def tools(
    _standards: str,
    **_: Unpack[Project],
) -> Result[FrozenList[Tool], Malformed]:
    return Ok(FrozenList((metrics.SCC,)))


def toolchain(context: Context) -> str:
    return " ".join((f"UV={context.pins.UV}", f"PYTHON={context.pins.PYTHON}"))


@std.effect.do
def checks(context: Context) -> std.effect.Steps[FrozenList[Check], Never]:
    environment = (
        ImportEnvironment.LOCKED
        if (yield from locked(context))
        else ImportEnvironment.ISOLATED
    )
    declared = yield from threaded(
        partial(declared_checks, context, environment=environment)
    )
    return declared


def declared_checks(
    context: Context,
    *,
    environment: ImportEnvironment,
) -> FrozenList[Check]:
    found = sides_of(context)
    shipped = ruff_shipped(context)
    return FrozenList((
        *(
            rewriting(check, files=found.files())
            for check in repository_checks(
                context,
                policy=partial(
                    defer(policies.policed),
                    standard=STANDARD_POLICY,
                    decoders=DECODERS,
                ),
                scan=partial(defer(scanned), files=found.files()),
                rule_config=FrozenList((
                    nearest(PYPROJECT.as_posix()),
                    units.ROLE,
                    units.PART_ROLE,
                )),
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
            tools=FrozenList(("RUFF",)),
            shipped=shipped,
            fix=Whole(run=partial(formatted, mode=Formatting.FIX)),
        ),
        Check(
            name="lint",
            run=Whole(run=partial(defer(linted), sources=found.files())),
            checkers=checkers_of(linted),
            units=units.LINT,
            tools=FrozenList(("RUFF",)),
            shipped=shipped,
            fix=Whole(run=partial(defer(relinted), sources=found.files())),
        ),
        types(context, environment=environment, files=found.files()),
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
    ))


GUIDED: Final = FrozenOrderedDict.of({
    **bool_rules.GUIDANCE,
    **direct_io.GUIDANCE,
    **deterministic_tests.GUIDANCE,
    **purity.GUIDANCE,
    **enum_rules.GUIDANCE,
    **failure_overlap.GUIDANCE,
    **module_sentinels.GUIDANCE,
    **chained_get.GUIDANCE,
    **web_literals.GUIDANCE,
    **collection_calls.GUIDANCE,
    **collection_returns.GUIDANCE,
    CLI_MAIN: cli_main.GUIDE,
    **immutability.GUIDANCE,
    **record_fields.GUIDANCE,
    **record_variants.GUIDANCE,
    **report_tables.GUIDANCE,
    **host_paths.GUIDANCE,
    **single_argument.GUIDANCE,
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
        argv=FrozenList((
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
        )),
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
    explore=exploration,
    formatter=Formatter(
        pin="RUFF",
        configs=FrozenList((PYPROJECT.as_posix(),)),
        format=formatted_text,
    ),
)
