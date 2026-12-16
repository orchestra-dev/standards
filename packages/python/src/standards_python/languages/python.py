from collections.abc import Iterable, Iterator
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from glob import escape
from hashlib import sha256
from importlib.resources import files
from itertools import compress
from pathlib import Path, PurePosixPath
from posixpath import relpath
from sys import stdlib_module_names
from typing import Final, Unpack, assert_never, final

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
from checks.languages.judging import (
    checkers_of,
    end_to_end_at,
    exceptions_at,
    read,
    ruled,
    texts,
    told,
    undecoded,
)
from checks.languages.shared import (
    NO_UVX,
    SCC,
    ItemMatching,
    Scan,
    Standard,
    ast_grep_report,
    duplication,
    into,
    manifest,
    picked,
    piped,
    policed,
    repository_checks,
    rules_fixed,
    shipped_standards,
    volume,
    with_project,
)
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Command,
    JobAllocation,
    MutationPrecision,
    PerDefinition,
    Rule,
    Timing,
    Toolchain,
    Whole,
)
from checks.plan.end_to_end import started
from checks.plan.units import PerRule
from checks.plan.verdicts import FAILED, NOT_STARTED, exited, stopped
from checks.runtime import schemas
from checks.runtime.markup import decode_xml
from checks.runtime.package import Formatter, Package, Readers, Teaching
from checks.runtime.process import appended, invoked, kept, removed
from checks.runtime.runner import log_of
from checks.runtime.temp import TMPDIR
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, collected, threaded
from std.files import (
    allocate_directory,
    read_bytes,
    write_bytes,
)
from std.record import record, stateful
from std.result import Err, Ok, Result, raised
from std.runtime import run
from std.schema import Malformed
lazy from checks.base.git_index import Entry, Snapshot
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.sides import Side
lazy from checks.plan.declaration import Context, Definition
lazy from checks.plan.tools import Tool
lazy from checks.plan.units import RuleFiles
lazy from checks.runtime.package import Project
lazy from checks.runtime.schemas import Decoders

from standards_python.languages import profiles, units, unused
from standards_python.languages.coverage_context import (
    HYPOTHESIS_PLUGIN,
    coverage_context_stamp,
)
from standards_python.languages.failure_overlap_checker import analyze_overlays
from standards_python.languages.files import (
    canonical,
    read_regular,
    regular,
    source_text,
)
from standards_python.languages.mutation_fates import (
    FILTERS,
    KILLERS,
    KILLERS_DIR,
    MUTMUT_VERSION,
    PREPARE,
    CoverageMembership,
    CoverageProvider,
    MembershipStatus,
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
    pytest_environment,
    recorded_coverage,
    recording_run,
)
from standards_python.languages.payloads import decode_pyproject
from standards_python.languages.ruff_policy import (
    ApiPolicy,
    Probe,
    project_role,
    scoped_findings,
)
from standards_python.languages.sourced import (
    PYPROJECT,
    SourceJudge,
    checked,
    cli_main_judged,
    declared_exceptions,
    indexed,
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
    cli_main,
    collection_returns,
    deterministic_tests,
    direct_io,
    enum_rules,
    failure_overlap,
    failure_probes,
    immutability,
    module_sentinels,
    policy,
    private_imports,
    purity,
    pyproject,
    record_fields,
    specialise,
    string_dispatch,
    structure,
    structured_fields,
    symbol_rules,
    vendor_calls,
    vulture,
)
from standards_python.rules.catalog import (
    CLI_MAIN,
    DETERMINISTIC_TEST_RULE_IDS,
    DIRECT_IO,
    FAILURE_OVERLAP,
    GUARDED_VENDOR_CALLS,
    PYTHON_CODE,
)
from standards_python.rules.collection_returns import (
    without_duplicate_loop_findings,
)
from standards_python.rules.commands import (
    MUTMUT_RUNNER,
    PYTEST_RUN,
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
from standards_python.rules.pyproject import Pyproject, skipped_rules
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
from standards_python.rules.vulture import SweepPairing, pairs_tests
lazy from standards_python.rules.dependencies import Use

DECODERS: Final[Decoders] = schemas.DECODERS | FrozenOrderedDict((
    schemas.declared(pyproject.PYPROJECT, decode=decode_pyproject),
))
HOME: Final = Path(str(files("standards_python"))).as_posix()
STANDARD_POLICY: Final = Standard(
    configuration=replace(PYTHON, home=HOME),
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
MUTANTS_RUN: Final = "mutants/checks-run"
MUTANT_INPUTS: Final = "mutants/checks-generation-inputs"


@final
@record
class Sides:
    sources: FrozenList[str]
    tests: FrozenList[str]

    def files(self) -> FrozenList[str]:
        return FrozenList(sorted((*self.sources, *self.tests)))

    def has(self, side: Side | None) -> bool:
        return side is None or bool(
            self.tests if side == "tests" else self.sources,
        )


def sides_of(context: Context) -> Sides:
    found = FrozenList(
        (side, entry.path.as_posix())
        for entry in project_entries(context.snapshot)
        if (side := PYTHON_CODE.side(entry.path.as_posix()))
    )
    return Sides(
        sources=FrozenList(path for side, path in found if side == "sources"),
        tests=FrozenList(path for side, path in found if side == "tests"),
    )


def holds(context: Context, *, name: str, text: bytes) -> bool:
    found = raised(run(read_regular(Path(context.project, name)), core_limit=1))
    return found is not None and text in found


def configured(context: Context, *, section: str) -> bool:
    contents = raised(
        run(read_regular(Path(context.project, PYPROJECT)), core_limit=1)
    )
    if contents is None:
        return False
    return any(
        line.startswith(section)
        for line in contents.decode(errors="replace").splitlines()
    )


def locked(context: Context) -> bool:
    return run(regular(lock_of(context)), core_limit=1).value


STANDARD: Final = Path(HOME, PYTHON_STANDARD).as_posix()


def ruff_of(context: Context) -> FrozenList[str]:
    return FrozenList(("uvx", "-q", f"ruff@{context.pins.RUFF}"))


class RuffExceptions(Enum):
    PROJECT = auto()
    DEFAULTS = auto()


def config_line(
    context: Context,
    *,
    shell: Iterable[str] = (),
    exceptions: RuffExceptions = RuffExceptions.PROJECT,
) -> Result[str, Malformed]:
    declared = declared_exceptions(context.project)
    if isinstance(declared, Err):
        return Err(declared.error)
    entries = (
        declared.value.entries if exceptions is RuffExceptions.PROJECT else ()
    )
    return Ok(ruff_config(entries, shell=shell, skipped=declared.value.skipped))


def standard_unless(context: Context, *, section: str) -> FrozenList[str]:
    if configured(context, section=section):
        return FrozenList()
    return FrozenList((STANDARD,))


def ruff_standalone(context: Context) -> bool:
    found = run(
        collected(
            regular(Path(context.project, name)) for name in units.RUFF_FILES
        ),
        core_limit=1,
    )
    return any(found.value)


def ruff_shipped(context: Context) -> FrozenList[str]:
    if configured(context, section="[tool.ruff") or ruff_standalone(context):
        return FrozenList()
    return FrozenList((STANDARD,))


def ruff_base(context: Context) -> FrozenList[str]:
    if ruff_standalone(context):
        return FrozenList(("--preview",))
    shipped = ruff_shipped(context)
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


def formatted(context: Context, *, flags: Iterable[str]) -> Verdict:
    excepted = config_line(context)
    if isinstance(excepted, Err):
        return undecoded(context, check="format", error=excepted.error)
    status = executed(
        context,
        check="format",
        argv=ruff(
            context,
            command="format",
            config=excepted.value,
            flags=flags,
        ),
    )
    return exited(status, missing=NO_UVX)


def formatted_text(
    context: Context,
    /,
    *,
    path: str,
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
            path,
            "-",
        ),
        text=text,
    )


def logged_text(context: Context, *, name: str) -> str:
    return raised(
        run(read_bytes(Path(context.logs, name)), core_limit=1)
    ).decode()


def stale_ruff(
    context: Context,
    *,
    defaults: str,
    sources: OrderedSequence[str],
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
    report = ruff_violations(
        logged_text(context, name="ruff-findings.json"),
        root=context.project,
    )
    if isinstance(report, Err):
        return undecoded(context, check="lint", error=report.error)
    scoped = FrozenList(
        scoped_findings(
            context, report.value, policy=policy, probe=Probe.UNEXCEPTED
        )
    )
    remaining = FrozenOrderedSet(
        ownership_findings(context, found=FrozenList(map(ruff_finding, scoped)))
    )
    listing = logged_text(context, name="ruff-files")
    ran = RuffRun(
        scanned=FrozenList(ruff_scanned(listing, root=context.project)),
        report=Ok(
            FrozenList(
                item for item in scoped if ruff_finding(item) in remaining
            )
        ),
    )
    stale = ruff_stale(
        ran,
        tracked=sources,
        exceptions=exceptions_at(context.project),
    )
    if isinstance(stale, Err):
        return undecoded(context, check="lint", error=stale.error)
    return stale.value


@final
@record
class LintConfigs:
    excepted: str
    defaults: str
    policy: ApiPolicy


def lint_configs(
    context: Context,
    *,
    sources: Iterable[str],
) -> Result[LintConfigs, Malformed]:
    loaded = pyproject_loaded(context.project)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    role = project_role(context, part=loaded.value)
    if isinstance(role, Err):
        return Err(role.error)
    shell = purity.effect_paths(loaded.value, paths=FrozenList(sources))
    excepted = config_line(context, shell=shell)
    if isinstance(excepted, Err):
        return Err(excepted.error)
    defaults = config_line(
        context, shell=shell, exceptions=RuffExceptions.DEFAULTS
    )
    if isinstance(defaults, Err):
        return Err(defaults.error)
    return Ok(
        LintConfigs(
            excepted=excepted.value,
            defaults=defaults.value,
            policy=ApiPolicy(
                role=role.value,
                shell=FrozenOrderedSet(map(PurePosixPath, shell)),
            ),
        )
    )


def ruff_stale_of(
    context: Context,
    *,
    configs: LintConfigs,
    sources: OrderedSequence[str],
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


def ownership_findings(
    context: Context,
    *,
    found: Iterable[Finding],
    ownership: ImportOwnership = ImportOwnership.REPORT,
) -> FrozenList[Finding]:
    paths = FrozenList(
        entry.path.as_posix() for entry in project_entries(context.snapshot)
    )
    candidates = FrozenList(
        PurePosixPath(path) for path in paths if PYTHON_CODE.holds(path)
    )
    return private_imports.private_imports(
        FrozenList(found),
        paths=paths,
        sources=texts(context.project, paths=candidates)
        if ownership is ImportOwnership.ENFORCE
        else FrozenOrderedDict(),
    )


def lint_report(
    context: Context, *, status: int, policy: ApiPolicy
) -> Outcome | Verdict:
    found = ruff_violations(
        logged_text(context, name="ruff.json"),
        root=context.project,
    )
    if isinstance(found, Err):
        return undecoded(context, check="lint", error=found.error)
    scoped = scoped_findings(
        context, found.value, policy=policy, probe=Probe.ACTIVE
    )
    remaining = ownership_findings(
        context,
        found=FrozenList(map(ruff_finding, scoped)),
        ownership=ImportOwnership.ENFORCE,
    )
    cleared = status == 1 and found.value and not remaining
    return Outcome(
        findings=remaining,
        status=0 if cleared else max(status, int(bool(remaining))),
    )


def lint_judged(
    context: Context,
    *,
    configs: LintConfigs,
    sources: OrderedSequence[str],
    status: int,
) -> Outcome | Verdict:
    found = lint_report(context, status=status, policy=configs.policy)
    if isinstance(found, Verdict):
        return found
    stale = ruff_stale_of(context, configs=configs, sources=sources)
    if isinstance(stale, Verdict):
        return stale
    return lint_outcome(found.findings, status=found.status, stale=stale)


def relinted(context: Context, *, sources: OrderedSequence[str]) -> Verdict:
    configs = lint_configs(context, sources=sources)
    if isinstance(configs, Err):
        return undecoded(context, check="lint", error=configs.error)
    status = into(
        context,
        check="lint",
        name="ruff.json",
        argv=ruff(
            context,
            command="check",
            config=configs.value.excepted,
            flags=("--fix", "--output-format=json"),
        ),
    )
    if status != 1:
        return exited(status, missing=NO_UVX)
    found = lint_report(context, status=status, policy=configs.value.policy)
    if isinstance(found, Verdict):
        return found
    return told(
        context,
        check="lint",
        outcome=reported(found.findings, status=found.status),
    )


def linted(context: Context, *, sources: OrderedSequence[str]) -> Verdict:
    configs = lint_configs(context, sources=sources)
    if isinstance(configs, Err):
        return undecoded(context, check="lint", error=configs.error)
    excepted = configs.value.excepted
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
    judged = lint_judged(
        context,
        configs=configs.value,
        sources=sources,
        status=status,
    )
    if isinstance(judged, Verdict):
        return judged
    return told(context, check="lint", outcome=judged)


def types_config(context: Context) -> str | None:
    if configured(context, section="[tool.basedpyright]"):
        return PYPROJECT
    root = Path(context.project).as_posix()
    path = STANDARD
    config = basedpyright_config(
        path,
        pyproject=decode_pyproject(
            source_text(raised(run(read_bytes(path), core_limit=1)))
        ),
        extra_paths=(f"{root}/src", root),
    )
    if isinstance(config, Err):
        _ = raised(
            run(
                write_bytes(
                    log_of(context, name="types"),
                    f"types: {config.error.message}\n".encode(),
                ),
                core_limit=1,
            )
        )
        return None
    _ = raised(
        run(
            write_bytes(
                Path(context.logs, "pyrightconfig.json"),
                f"{config.value}\n".encode(),
            ),
            core_limit=1,
        )
    )
    return Path(context.logs).as_posix()


def type_report(context: Context) -> Result[FrozenList[Finding], Malformed]:
    return type_findings(
        logged_text(context, name="basedpyright.json"),
        root=context.project,
    )


def type_checked(
    context: Context,
    *,
    check: str,
    prefix: str,
    files: OrderedSequence[str],
) -> int | Verdict:
    config = types_config(context)
    if config is None:
        return FAILED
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
    status = into(
        context,
        check=check,
        name=f"{prefix}basedpyright.json",
        argv=(
            "uvx",
            "-q",
            f"basedpyright@{context.pins.BASEDPYRIGHT}",
            "--project",
            config,
            "--pythonpath",
            logged_text(context, name=environment).strip(),
            "--outputjson",
            *files,
        ),
    )
    return NO_UVX if status == NOT_STARTED else status


def typed(context: Context, *, files: OrderedSequence[str]) -> Verdict:
    status = type_checked(context, check="types", prefix="", files=files)
    if isinstance(status, Verdict):
        return status
    found = type_report(context)
    if isinstance(found, Err):
        return undecoded(context, check="types", error=found.error)
    return told(
        context,
        check="types",
        outcome=reported(found.value, status=status),
    )


def types(context: Context, *, files: OrderedSequence[str]) -> Check:
    return Check(
        name="types",
        run=Whole(run=partial(typed, files=files))
        if locked(context)
        else NO_LOCK,
        checkers=checkers_of(typed),
        units=units.TYPES,
        tools=FrozenList(("BASEDPYRIGHT",)),
        options=CheckOptions(toolchain=Toolchain.PINNED),
        shipped=standard_unless(context, section="[tool.basedpyright]"),
    )


def failed_tests(context: Context, *, check: str, report: Path) -> Verdict:
    contents = raised(run(read_regular(report), core_limit=1))
    if contents is None:
        return Verdict(status=Failed())
    decoded = decode_xml(contents.decode(errors="replace"))
    if isinstance(decoded, Err):
        return undecoded(context, check=check, error=decoded.error)
    return Verdict(
        status=Failed(),
        findings=FrozenList(failures(context.project, report=decoded.value)),
    )


def recorder(context: Context) -> FrozenList[str]:
    found = invoked(context, argv=(*UV_RUN, "python", "-c", FINDS_RECORDER))
    return FrozenList(("-p", RECORDER)) if found.status == 0 else FrozenList()


def basetemp(context: Context, *, check: str) -> FrozenList[str]:
    match context.environment.get(TMPDIR):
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
    context: Context,
    *,
    check: str,
    arguments: Iterable[str],
) -> Verdict | Unfound | None:
    report = Path(context.logs, f"{check}.xml")
    _ = run(
        threaded(partial(report.unlink, missing_ok=True)), core_limit=1
    ).value
    flags = (
        *arguments,
        *basetemp(context, check=check),
        f"--junitxml={report.as_posix()}",
        "-o",
        "junit_family=xunit1",
    )
    match (
        recording_run(
            context,
            prefix=PYTEST_RUN,
            arguments=flags,
            log=log_of(context, name=check),
        )
        if RECORDER in arguments
        else appended(
            context,
            argv=(*PYTEST_RUN, *flags),
            log=log_of(context, name=check),
            env=pytest_environment(context),
        )
    ):
        case 0:
            return None
        case status if status == NOT_STARTED:
            return NO_UV
        case status if status == USAGE_ERROR:
            return Unfound(
                failed=failed_tests(context, check=check, report=report)
            )
        case _:
            return failed_tests(context, check=check, report=report)


def uncollected(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> FrozenList[str] | Verdict:
    files = FrozenOrderedSet(map(test_file, selected))
    done = invoked(
        context,
        argv=(
            *PYTEST_RUN,
            *RELEASE,
            "--collect-only",
            *files,
        ),
        env=pytest_environment(context),
    )
    match done.status:
        case 0 | 5:
            listed = done.stdout.decode(errors="replace")
            return FrozenList(uncollected_ids(selected, listed=listed))
        case status if status == NOT_STARTED:
            return NO_UV
        case _:
            return FrozenList()


def pytest_verdict(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> Verdict | Unfound:
    failed = pytested(
        context,
        check="test",
        arguments=(*recorder(context), *RELEASE, *selected),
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
    context: Context,
    *,
    selected: OrderedSequence[str],
    failed: Verdict,
) -> Verdict:
    lost = uncollected(context, selected=selected)
    if isinstance(lost, Verdict):
        return lost
    if not lost:
        return failed
    kept = FrozenList(test for test in selected if test not in lost)
    ran = (
        judged(pytest_verdict(context, selected=kept))
        if kept
        else Verdict(status=Passed())
    )
    return unrun_of(ran, missing=lost)


def tested(context: Context, *, selected: Iterable[str]) -> Verdict:
    tests = FrozenList(selected)
    files = FrozenOrderedSet(test_file(test) for test in tests)
    regular_files = run(
        collected(regular(Path(context.project, file)) for file in files),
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
        judged_run(context, selected=runnable),
        missing=missing,
    )


def judged_run(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    match first := pytest_verdict(context, selected=selected):
        case Unfound(failed=failed):
            return collected_run(context, selected=selected, failed=failed)
        case Verdict():
            return first
        case _:
            assert_never(first)


def tests(context: Context) -> FrozenList[Check]:
    if not locked(context):
        return FrozenList((
            Check(name="test", run=NO_LOCK, checkers=checkers_of(tested)),
        ))
    return FrozenList((
        Check(
            name="test",
            run=tested,
            checkers=checkers_of(tested),
            units=units.TESTS,
            shipped=FrozenList((HYPOTHESIS_PLUGIN,)),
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
        passed=FrozenList(passing_functions(scores)),
        owned=FrozenOrderedDict(function_findings(scores)),
    )


def shell_only(
    context: Context,
    *,
    sources: OrderedSequence[str],
) -> Result[FrozenList[str], Malformed]:
    loaded = pyproject_loaded(context.project)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    cores = purity.core_modules(loaded.value)
    return Ok(
        FrozenList(
            path for path in sources if purity.in_shell(path, cores=cores)
        ),
    )


def mutated(
    context: Context,
    *,
    shell: Iterable[str],
    definitions: Iterable[Definition],
) -> Verdict:
    selected = FrozenList(definitions)
    patterns = mutant_patterns(selected)
    if not patterns:
        return Verdict(status=Passed())
    probe = executed(
        context,
        check="mutation",
        argv=(*UV_RUN, "python", "-c", FORK),
    )
    stop = stopped(probe, missing=NO_UV, failure=NO_FORK)
    if stop is not None:
        return stop
    run_mutants(context)
    unmutated = FrozenList(map(escape, shell))
    plan = prepare_mutations(context, definitions=selected, unmutated=unmutated)
    if isinstance(plan, Verdict):
        return plan
    work = plan
    if work is not None and not work.selected:
        return score_mutants(context, definitions=selected, work=work)
    trial = tried_mutants(
        context,
        patterns=patterns,
        work=work,
        unmutated=unmutated,
    )
    return mutants_judged(context, definitions=selected, trial=trial)


@final
@stateful
class MutationTrial:
    status: int
    work: MutationWork | None
    killers: Path | None
    unmutated: FrozenList[str]


def tried_mutants(
    context: Context,
    *,
    patterns: OrderedSequence[str],
    work: MutationWork | None,
    unmutated: OrderedSequence[str],
) -> MutationTrial:
    run_log = Path(context.logs, "mutmut-run")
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
    status = appended(
        context,
        argv=mutmut_run(
            unmutated,
            patterns=work.selected if work is not None else patterns,
            jobs=context.jobs,
            plugin=KILLERS if killers is not None else None,
            coverage=mutation_coverage(
                work,
                path=killers / "coverage.json",
                context=context,
                unmutated=unmutated,
            )
            if work is not None and killers is not None
            else None,
        ),
        log=str(run_log),
        env=FrozenOrderedDict[str, str](((KILLERS_DIR, str(killers)),))
        if killers is not None
        else None,
    )
    return MutationTrial(
        status=status,
        work=work,
        killers=killers,
        unmutated=FrozenList(unmutated),
    )


def prepare_mutations(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
    unmutated: OrderedSequence[str],
) -> MutationWork | Verdict | None:
    plan_mutations = context.plan_mutations
    if plan_mutations is None:
        return None
    if not mutations_prepared(context.project):
        status = executed(
            context,
            check="mutation",
            argv=(
                *UV_RUN,
                "python",
                PREPARE,
                str(context.jobs),
                *unmutated,
            ),
        )
        if status:
            return FAILED
        rejected = types_filtered(context)
        if rejected is not None:
            version = Path(context.project, MUTMUT_VERSION)
            _ = run(
                threaded(partial(version.unlink, missing_ok=True)), core_limit=1
            ).value
            return rejected
    work = ready_mutations(
        context,
        definitions=definitions,
        plan_mutations=plan_mutations,
        unmutated=unmutated,
    )
    if not needs_coverage_discovery(work):
        return work
    status = executed(
        context,
        check="mutation",
        argv=mutmut_run(
            unmutated,
            patterns=(),
            jobs=context.jobs,
            coverage=coverage_discovery(
                context,
                path=Path(context.logs, "coverage-discovery.json"),
                unmutated=unmutated,
            ),
        ),
    )
    if status:
        return FAILED
    discovered = ready_mutations(
        context,
        definitions=definitions,
        plan_mutations=plan_mutations,
        unmutated=unmutated,
    )
    return (
        FAILED
        if isinstance(discovered, MutationWork)
        and discovered.membership is MembershipStatus.PENDING
        else discovered
    )


def types_filtered(context: Context) -> Verdict | None:
    sources = generated_sources(context.project)
    if not sources:
        return None
    status = type_checked(
        context, check="mutation", prefix="mutants-", files=sources
    )
    if isinstance(status, Verdict):
        return status
    found = type_findings(
        logged_text(context, name="mutants-basedpyright.json"),
        root=context.project,
    )
    if isinstance(found, Err):
        return undecoded(context, check="mutation", error=found.error)
    counted = filter_generated(context.project, findings=found.value)
    if isinstance(counted, Err):
        return undecoded(context, check="mutation", error=counted.error)
    kept(
        log_of(context, name="mutation"),
        text=f"{counted.value.text()}\n".encode(),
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


def ready_mutations(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
    plan_mutations: PlanMutations,
    unmutated: OrderedSequence[str],
) -> MutationWork | Verdict:
    effective = effective_coverage(context, unmutated=unmutated)
    recorded = (
        None
        if effective is not None
        else recorded_membership(context, unmutated=unmutated)
    )
    prepared = mutation_work(
        context.project,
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
        execution=execution_stamp(context, excluded=unmutated),
    )
    if isinstance(prepared, Err):
        return undecoded(context, check="mutation", error=prepared.error)
    work = prepared.value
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


def reusable_generation(project: str, *, inputs: str | None) -> bool:
    return (
        inputs is not None
        and read(project, path=MUTANT_INPUTS) == inputs
        and bool(read(project, path=MUTMUT_VERSION))
    )


def reset_mutants(project: str, *, inputs: str | None) -> Effect[None, OSError]:
    folder = Path(project, "mutants")
    removed_folder = threaded(partial(removed, folder.as_posix()))
    fresh = removed_folder >> threaded(folder.mkdir, catching=OSError)
    return (
        fresh >> write_bytes(Path(project, MUTANT_INPUTS), inputs.encode())
        if inputs is not None
        else fresh
    )


def run_mutants(context: Context) -> None:
    if read(context.project, path=MUTANTS_RUN) == context.logs:
        return
    inputs = mutant_inputs(context)
    marker = write_bytes(
        Path(context.project, MUTANTS_RUN), context.logs.encode()
    )
    work = (
        marker
        if reusable_generation(context.project, inputs=inputs)
        else reset_mutants(context.project, inputs=inputs) >> marker
    )
    _ = raised(run(work, core_limit=1))


def mutants_judged(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
    trial: MutationTrial,
) -> Verdict:
    told_run = raised(
        run(read_bytes(Path(context.logs, "mutmut-run")), core_limit=1)
    )
    kept(log_of(context, name="mutation"), text=told_run)
    if NOTHING_MATCHES in told_run and trial.work is None:
        return Verdict(status=Passed())
    if trial.status:
        return FAILED
    return score_mutants(
        context, definitions=definitions, work=trial.work, trial=trial
    )


def observed_work(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
    trial: MutationTrial,
) -> MutationWork | None:
    work = trial.work
    plan_mutations = context.plan_mutations
    if (
        work is None
        or work.membership is MembershipStatus.VERIFIED
        or work.coverage_provider is CoverageProvider.MUTMUT
        or plan_mutations is None
    ):
        return work
    observed = ready_mutations(
        context,
        definitions=definitions,
        plan_mutations=plan_mutations,
        unmutated=trial.unmutated,
    )
    return observed if isinstance(observed, MutationWork) else work


def score_mutants(
    context: Context,
    *,
    definitions: OrderedSequence[Definition],
    work: MutationWork | None,
    trial: MutationTrial | None = None,
) -> Verdict:
    modules = FrozenList(
        FrozenOrderedSet(each.path.as_posix() for each in definitions)
    )
    metadata = reused(
        module_metadata(context.project, modules=modules), work=work
    )
    ran = MutmutRun(metadata=FrozenOrderedDict.of(metadata))
    judged = judge_mutmut(ran, definitions=definitions)
    if isinstance(judged, Err):
        return undecoded(context, check="mutation", error=judged.error)
    if trial is not None and work is not None and trial.killers is not None:
        observed = observed_work(context, definitions=definitions, trial=trial)
        if observed is not None:
            observed.plan.observe(
                mutation_observations(
                    ran,
                    definitions=definitions,
                    selected=FrozenOrderedSet(work.selected),
                    killers=trial.killers,
                )
            )
    return replace(
        mutation_verdict(context, scores=judged.value),
        duration_by_scope=FrozenOrderedDict(
            measured_scopes(judged.value, run=ran, work=work)
        ),
        unrun=FrozenOrderedDict(
            (each.definition.scope, Reason(text=unfinished.text()))
            for each in judged.value
            if (unfinished := next(iter(each.unjudged()), None)) is not None
        ),
    )


def mutation(
    context: Context, *, sources: OrderedSequence[str]
) -> FrozenList[Check]:
    if not sources:
        return FrozenList()
    if not locked(context):
        return FrozenList((
            Check(name="mutation", run=NO_LOCK, checkers=checkers_of(mutated)),
        ))
    found = shell_only(context, sources=sources)
    if isinstance(found, Err):
        failed = Verdict(status=Failed(reason=Reason(text=found.error.message)))
        return FrozenList((
            Check(name="mutation", run=failed, checkers=checkers_of(mutated)),
        ))
    shell = found.value
    return FrozenList((
        Check(
            name="mutation",
            run=PerDefinition(
                run=partial(mutated, shell=shell),
                mutation_selection=MutationPrecision.EXACT,
            ),
            checkers=checkers_of(mutated),
            shipped=FrozenList((HYPOTHESIS_PLUGIN,)),
            units=units.mutation(
                FrozenList(path for path in sources if path not in shell),
            ),
            options=CheckOptions(
                jobs=JobAllocation.SHARED,
                timing=Timing.REPORT,
                toolchain=Toolchain.PINNED,
            ),
        ),
    ))


STANDARD_MODULES: Final = FrozenList(sorted(stdlib_module_names))


def guarded_calls(
    context: Context,
    *,
    files: OrderedSequence[str],
) -> Result[Outcome, Malformed]:
    root = context.project
    declared = sourced_pyproject(context)
    if isinstance(declared, Err):
        return Err(declared.error)
    exceptions = declared_exceptions(root)
    if isinstance(exceptions, Err):
        return Err(exceptions.error)
    return Ok(
        vendor_calls.run(
            declared.value,
            sources=texts(root, paths=files),
            exceptions=exceptions.value,
            standard=STANDARD_MODULES,
        ),
    )


def rule_scans(
    files: OrderedSequence[str],
    *,
    declared: Pyproject,
) -> FrozenList[Scan]:
    return FrozenList((
        Scan(
            config=Path(HOME, RULES_CONFIG).as_posix(),
            files=FrozenList(map(PurePosixPath, files)),
            item_matching=ItemMatching.UNNAMED,
        ),
        Scan(
            config=Path(HOME, RULES_CORE_CONFIG).as_posix(),
            files=FrozenList(
                map(PurePosixPath, purity.core_paths(declared, paths=files))
            ),
            item_matching=ItemMatching.UNNAMED,
        ),
    ))


def scanned(
    context: Context,
    *,
    files: Iterable[str],
    selected: Iterable[str],
) -> Verdict:
    loaded = pyproject_loaded(context.project)
    if isinstance(loaded, Err):
        return undecoded(context, check="rules", error=loaded.error)
    role = project_role(context, part=loaded.value)
    if isinstance(role, Err):
        return undecoded(context, check="rules", error=role.error)
    chosen = FrozenList(picked(files, selected=selected))
    scans = with_project(
        context,
        scans=rule_scans(chosen, declared=loaded.value),
    )
    if isinstance(scans, Verdict):
        return scans
    report = ast_grep_report(context, scans=scans)
    if isinstance(report, Verdict):
        return report
    return ruled(
        context,
        check="rules",
        judge=partial(
            banned_judged,
            context,
            report=report,
            files=chosen,
            owned=FrozenList(FrozenOrderedSet(map(package_of, files))),
            policy=banned.RuleScope(
                unchecked=FrozenList(
                    FrozenOrderedSet(files) - FrozenOrderedSet(chosen)
                ),
                role=role.value,
                shell=FrozenOrderedSet(
                    purity.shell_paths(loaded.value, paths=chosen)
                ),
            ),
        ),
    )


def rules_rewritten(
    context: Context, *, files: OrderedSequence[str]
) -> Verdict:
    loaded = pyproject_loaded(context.project)
    if isinstance(loaded, Err):
        return undecoded(context, check="rules", error=loaded.error)
    declared = declared_exceptions(context.project)
    if isinstance(declared, Err):
        return undecoded(context, check="rules", error=declared.error)
    return rules_fixed(
        context,
        scans=rule_scans(files, declared=loaded.value),
        exceptions=declared.value,
    )


def python_rule_paths(
    *, shipped: RuleFiles
) -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict.of(shipped()) | FrozenOrderedDict.of({
        DIRECT_IO: PurePosixPath(HOME, "rules/direct_io.py"),
        **FrozenOrderedDict(
            (rule, PurePosixPath(HOME, "rules/deterministic_tests.py"))
            for rule in DETERMINISTIC_TEST_RULE_IDS
        ),
    })


def rewriting(check: Check, *, files: OrderedSequence[str]) -> Check:
    grain = check.units.grain
    if check.name != "rules" or not isinstance(grain, PerRule):
        return check
    return replace(
        check,
        units=replace(
            check.units,
            grain=replace(
                grain, rules=partial(python_rule_paths, shipped=grain.rules)
            ),
        ),
        fix=Whole(run=partial(rules_rewritten, files=files)),
    )


def banned_judged(
    context: Context,
    *,
    report: str,
    files: OrderedSequence[str],
    owned: Iterable[str],
    policy: banned.RuleScope,
) -> Result[Outcome, Malformed]:
    declared = declared_exceptions(context.project)
    if isinstance(declared, Err):
        return Err(declared.error)
    sources = texts(context.project, paths=files)
    named = FrozenOrderedSet(
        ast_grep.named_files(FrozenList(files), exceptions=declared.value)
    )
    matched = ast_grep.located(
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
    if isinstance(matched, Err):
        return Err(matched.error)
    suites = end_to_end_at(context)
    if suites.problems:
        return Ok(summarized(suites.problems))
    candidates = started(
        structured_fields.reported(
            matched.value, sources=sources, shell=policy.shell
        ),
        suites=suites.suites,
    )
    chosen = without_duplicate_loop_findings(
        candidates,
        sources=sources,
        index=partial(indexed, root=Path(context.project)),
    )
    return Ok(
        banned.run(
            FrozenList(chosen),
            sources=sources,
            exceptions=declared.value,
            standard=FrozenList((*STANDARD_MODULES, *owned)),
            scope=policy,
        ),
    )


def symbol_rules_judged(
    context: Context, *, files: Iterable[str]
) -> Result[Outcome, Malformed]:
    declared = pyproject_loaded(context.project)
    if isinstance(declared, Err):
        return Err(declared.error)
    root = Path(context.project)
    exceptions = replace(
        exceptions_at(context.project), skipped=skipped_rules(declared.value)
    )
    return Ok(
        symbol_rules.run(
            root.absolute(),
            sources=texts(context.project, paths=files),
            exceptions=exceptions,
            index=partial(indexed, root=root),
            decorators=declared.value.tools.record_decorators,
        ),
    )


def overlaps_checked(
    context: Context,
    *,
    prepared: OrderedMapping[PurePosixPath, failure_probes.Overlay],
) -> Result[FrozenList[failure_overlap.Candidate], Malformed]:
    config = types_config(context)
    if config is None:
        return Err(
            Malformed(
                message="could not configure basedpyright for failure overlap"
            )
        )
    path = (
        Path(context.project, config)
        if config == PYPROJECT
        else Path(config, "pyrightconfig.json")
    )
    name = "failure-overlap-environment"
    status = into(
        context,
        check=FAILURE_OVERLAP,
        name=name,
        argv=("uv", "run", "--frozen", "-q", "python", "-c", ENVIRONMENT),
    )
    if status:
        return Err(
            Malformed(
                message="could not resolve the project interpreter for failure overlap"
            )
        )
    root = Path(context.project).absolute()
    reported = analyze_overlays(
        context,
        pythonpath=logged_text(context, name=name).strip(),
        config=path.as_posix(),
        overlays=FrozenOrderedDict(
            (root / file, each.text) for file, each in prepared.items()
        ),
    )
    if isinstance(reported, Err):
        return Err(reported.error)
    return failure_probes.confirmed(
        prepared,
        reported=FrozenOrderedDict(
            (PurePosixPath(file.relative_to(root)), diagnostics)
            for file, diagnostics in reported.value.items()
        ),
    )


def failure_overlap_judged(
    context: Context, *, files: OrderedSequence[str]
) -> Result[Outcome, Malformed]:
    exceptions = declared_exceptions(context.project)
    if isinstance(exceptions, Err):
        return Err(exceptions.error)
    root = Path(context.project).absolute()
    sources = texts(context.project, paths=files)
    candidates = FrozenList(
        failure_overlap.candidates(sources, index=partial(indexed, root=root))
    )
    prepared = failure_probes.overlays(sources=sources, candidates=candidates)
    checked = (
        overlaps_checked(context, prepared=prepared)
        if prepared
        else Ok(FrozenList[failure_overlap.Candidate]())
    )
    if isinstance(checked, Err):
        return Err(checked.error)
    return Ok(
        failure_overlap.outcome(
            checked.value,
            paths=FrozenList(sources),
            exceptions=exceptions.value,
        )
    )


def bool_rules_judged(
    context: Context, *, files: OrderedSequence[str]
) -> Result[Outcome, Malformed]:
    root = Path(context.project).absolute()
    declared = pyproject_loaded(context.project)
    if isinstance(declared, Err):
        return Err(declared.error)
    excepted = declared_exceptions(context.project)
    if isinstance(excepted, Err):
        return Err(excepted.error)
    return Ok(
        bool_rules.run(
            root,
            sources=texts(context.project, paths=files),
            shell=FrozenOrderedSet(
                purity.shell_paths(declared.value, paths=files)
            ),
            exceptions=excepted.value,
            index=partial(indexed, root=root),
        ),
    )


def dependency_folders(
    context: Context,
    *,
    taken: Snapshot,
) -> Result[FrozenList[str], Malformed]:
    root = run(canonical(Path(taken.root)), core_limit=1).value
    found = dependencies(context)
    if isinstance(found, Err):
        return Err(found.error)
    resolved = run(collected(map(canonical, found.value)), core_limit=1).value
    return Ok(
        FrozenList(
            place.relative_to(root).as_posix() or "."
            for place in resolved
            if place.is_relative_to(root)
        ),
    )


def named_dependent(place: Path, *, name: str) -> tuple[str, Path]:
    return name, place


def dependents(
    taken: Snapshot,
    *,
    folder: str,
    name: str,
    members: OrderedMapping[Path, Pyproject],
) -> Iterator[tuple[str, Use]]:
    places = run(
        collected(
            canonical(Path(taken.root, dependent))
            >> partial(named_dependent, name=dependent)
            for dependent in manifest_folders(taken, folder=folder)
        ),
        core_limit=1,
    ).value
    for dependent, place in places:
        member = members.get(place)
        declared = (
            Ok(member) if member is not None else pyproject_at(place.as_posix())
        )
        if use := dependent_use(
            declared,
            dependent=dependent,
            folder=folder,
            name=name,
        ):
            yield dependent, use


def caller_entries(
    context: Context,
    *,
    side: Side,
) -> Result[FrozenList[Entry], Malformed]:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return Ok(FrozenList())
    taken = snapshot.value
    folder = folder_of(taken)
    declared = pyproject_loaded(context.project)
    if isinstance(declared, Err):
        return Err(declared.error)
    folders = dependency_folders(context, taken=taken)
    if isinstance(folders, Err):
        return Err(folders.error)
    members = member_manifests(context)
    if isinstance(members, Err):
        return Err(members.error)
    name = declared.value.name
    return Ok(
        FrozenList((
            *own_callers(taken, side=side),
            *(
                entry
                for found in folders.value
                for entry in python_entries(taken, folder=found, side="sources")
            ),
            *(
                entry
                for found, use in dependents(
                    taken,
                    folder=folder,
                    name=name,
                    members=members.value,
                )
                for entry in python_entries(
                    taken,
                    folder=found,
                    side=called_side(use),
                )
            ),
        )),
    )


def callers(
    context: Context,
    *,
    side: Side,
) -> Result[FrozenList[str], Malformed]:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return Ok(FrozenList())
    taken = snapshot.value
    found = caller_entries(context, side=side)
    if isinstance(found, Err):
        return Err(found.error)
    return Ok(
        FrozenList(
            relpath(entry.path, folder_of(taken)) for entry in found.value
        ),
    )


def tested_callers(
    context: Context,
    *,
    pairing: SweepPairing,
) -> Result[FrozenList[str] | None, Malformed]:
    if pairing is SweepPairing.INDEPENDENT:
        return Ok(None)
    found = callers(context, side="tests")
    if isinstance(found, Err):
        return found
    return Ok(found.value)


def vultured(
    context: Context,
    *,
    files: OrderedSequence[str],
    side: Side,
) -> Result[Outcome, Malformed]:
    cwd = context.project
    excepted = exceptions_at(cwd)
    paired = pairs_tests(side, entries=excepted.entries, paths=files)
    found = callers(context, side=side)
    if isinstance(found, Err):
        return Err(found.error)
    tested = tested_callers(
        context,
        pairing=SweepPairing.REQUIRED if paired else SweepPairing.INDEPENDENT,
    )
    if isinstance(tested, Err):
        return Err(tested.error)
    declared = pyproject_loaded(cwd)
    if isinstance(declared, Err):
        return Err(declared.error)
    sources = texts(cwd, paths=(*files, *found.value, *(tested.value or ())))
    reach = unused.Reach(
        callers=found.value,
        tests=tested.value,
        loaded=unused.loaded_names(
            declared.value,
            paths=files,
            sources=sources,
        ),
    )
    return Ok(
        unused.swept(
            side,
            paths=files,
            reach=reach,
            sources=sources,
            excepted=excepted,
        ),
    )


def rules(context: Context) -> FrozenOrderedDict[str, Rule[SourceJudge]]:
    return FrozenOrderedDict.of({
        "immutability": Rule[SourceJudge](
            judge=partial(
                sourced,
                judge=partial(
                    immutability.run,
                    index=partial(indexed, root=Path(context.project)),
                ),
            ),
            units=units.SYMBOL_RULES,
        ),
        "symbol-rules": Rule[SourceJudge](
            judge=symbol_rules_judged, units=units.SYMBOL_RULES
        ),
        FAILURE_OVERLAP: Rule[SourceJudge](
            judge=failure_overlap_judged,
            units=units.FAILURE_OVERLAP,
            tools=FrozenList(("BASEDPYRIGHT",)),
        ),
        "bool-rules": Rule[SourceJudge](
            judge=bool_rules_judged, units=units.BOOLEAN_RULES
        ),
        "purity": Rule[SourceJudge](judge=pure, units=units.purity(context)),
        "structure": Rule[SourceJudge](
            judge=partial(sourced, judge=structure.run),
            units=units.SOURCED,
        ),
        GUARDED_VENDOR_CALLS: Rule[SourceJudge](
            judge=guarded_calls,
            units=units.guarded(context),
        ),
        CLI_MAIN: Rule[SourceJudge](
            judge=cli_main_judged, units=units.CLI_MAIN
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


def imports(context: Context) -> FrozenList[Check]:
    if (
        not holds(context, name=PYPROJECT, text=b"tool.importlinter")
        and not run(
            regular(Path(context.project, CONTRACTS)), core_limit=1
        ).value
    ):
        return FrozenList()
    environment = (
        ImportEnvironment.LOCKED
        if locked(context)
        else ImportEnvironment.ISOLATED
    )
    argv = import_linter(context.pins, environment=environment)
    return FrozenList((
        Check(
            name="imports",
            run=Command(argv=argv),
            checkers=checkers_of(imports),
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
    return Ok(FrozenList((SCC,)))


def toolchain(context: Context) -> str:
    return " ".join((f"UV={context.pins.UV}", f"PYTHON={context.pins.PYTHON}"))


def checks(context: Context) -> FrozenList[Check]:
    found = sides_of(context)
    return FrozenList((
        *(
            rewriting(check, files=found.files())
            for check in repository_checks(
                context,
                policy=partial(
                    policed,
                    standard=STANDARD_POLICY,
                    decoders=DECODERS,
                ),
                scan=partial(scanned, files=found.files()),
                rule_config=FrozenList((
                    *manifest(PYPROJECT),
                    units.ROLE,
                    units.PART_ROLE,
                )),
                shipped=shipped_standards(
                    STANDARD_POLICY.configuration,
                    standards=HOME,
                ),
            )
        ),
        Check(
            name="format",
            run=Whole(run=partial(formatted, flags=("--check",))),
            checkers=checkers_of(formatted),
            units=units.FORMAT,
            tools=FrozenList(("RUFF",)),
            shipped=ruff_shipped(context),
            fix=Whole(run=partial(formatted, flags=())),
        ),
        Check(
            name="lint",
            run=Whole(run=partial(linted, sources=found.files())),
            checkers=checkers_of(linted),
            units=units.LINT,
            tools=FrozenList(("RUFF",)),
            shipped=ruff_shipped(context),
            fix=Whole(run=partial(relinted, sources=found.files())),
        ),
        types(context, files=found.files()),
        *tests(context),
        *(
            rule_check(check, row=row, found=found)
            for check, row in rules(context).items()
            if found.has(row.side)
        ),
        *imports(context),
        *mutation(context, sources=found.sources),
        duplication(context, formats="python"),
        volume("py,pyw"),
    ))


GUIDED: Final = FrozenOrderedDict.of({
    **bool_rules.GUIDANCE,
    **direct_io.GUIDANCE,
    **deterministic_tests.GUIDANCE,
    **purity.GUIDANCE,
    **enum_rules.GUIDANCE,
    **failure_overlap.GUIDANCE,
    **module_sentinels.GUIDANCE,
    **collection_returns.GUIDANCE,
    CLI_MAIN: cli_main.GUIDE,
    **immutability.GUIDANCE,
    **record_fields.GUIDANCE,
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


LANGUAGE: Final = Package(
    language="python",
    files=PYTHON_CODE,
    tools=tools,
    checks=checks,
    toolchain=toolchain,
    teaching=teaching,
    cores=profiles.core_settings,
    formatter=Formatter(
        pin="RUFF",
        configs=FrozenList((PYPROJECT,)),
        format=formatted_text,
    ),
)
