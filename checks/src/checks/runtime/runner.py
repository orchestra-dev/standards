from contextlib import ExitStack, nullcontext
from dataclasses import field, replace
from enum import Enum, auto
from functools import cached_property, partial, reduce, wraps
from math import ceil
from os import pathsep
from pathlib import Path, PurePosixPath
from typing import Final, Protocol, assert_never, final
lazy from collections.abc import (
    Callable,
    Iterable,
    Iterator,
)
lazy from contextlib import AbstractContextManager

import librarian.shell.execution
import std.files
from librarian.core import execution, verification
from librarian.core.collection import Miscollected
from librarian.core.declarations import Misdeclared
from librarian.core.dependencies import (
    DependencyBehind,
    DependencyUnindexed,
    Reinstalled,
)
from librarian.core.hermetic import (
    EnvironmentFailed,
    InstallationScope,
    Isolation,
    ProcessProfile,
)
from librarian.core.holds import Commit
from librarian.core.keys import (
    GraphChanged,
    IndexBehind,
    IndexerMissing,
    InterpreterLags,
    NoIndex,
    Unlocked,
)
from librarian.core.packages import DuplicatePackage
from librarian.core.receipts import Coverage, Step
from librarian.core.tree import InvalidPath
from librarian.core.verification import ScopeName
from librarian.shell.interfaces.verification import Checks, Driver, Reply
from librarian.shell.results import private_outcomes
from std import blocking, runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedCollection,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
    duplicates,
)
from std.effect import Effect
from std.record import record, stateful
from std.result import Err, Ok, Result, catching, raised
lazy from librarian.core.hermetic import RunnerProfile, TreeRun, Unrunnable
lazy from librarian.core.keys import KeyingRefused
lazy from librarian.shell.interfaces.library import CommandGraph, Keys
lazy from librarian.shell.pytest_audit import PytestRun

from checks.base.values import (
    Failed,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
    status_name,
)
from checks.plan.budget import (
    CEILING,
    LINE_SECONDS,
    MUTATION_BATCH_SECONDS,
    UNMEASURED,
    CheckTimeoutError,
    batch_room,
    batched,
    budget_of,
    lasted_after,
    scaled_budget,
    timeout_message,
)
from checks.plan.command_checks import (
    CHECKS_TOML,
    CommandCheck,
    argv,
    command_verdict,
    units_of,
)
from checks.plan.declaration import (
    Check,
    Command,
    JobAllocation,
    MutationPrecision,
    PerDefinition,
    ProgramLookup,
    Toolchain,
    Whole,
    Workspace,
    program_path,
)
from checks.plan.receipts import IMPORTED
from checks.plan.results import (
    CheckResult,
    Judged,
    Kind,
    Logged,
    LoggedRun,
    RunStatus,
    exit_code,
    run_status,
    status_of,
)
from checks.plan.selection import (
    MUTATION,
    Declaration,
    Evidence,
    Plan,
    Planned,
    Scoped,
    check_name,
    chosen_checks,
    chosen_command_checks,
    command_check_name,
    credited,
    declared_check,
    declared_name,
    declared_status,
    plan,
    selection_errors,
    settled_results,
    unproven,
)
from checks.plan.stream import Indexing, RunResult, check_line
from checks.plan.units import PerCase, PerMutant, PerRule, PerTest
from checks.plan.verdicts import explained
from checks.runtime import (
    durations,
    measurements,
    notes,
    process,
    pytest_audit,
    queue_evidence,
    receipts,
)
from checks.runtime.adapters import completed
from checks.runtime.budget import bounded
from checks.runtime.cache import workers
from checks.runtime.git import repository, resolved, top, tracks_modes
from checks.runtime.installed_tools import packaged_pins
from checks.runtime.keying import (
    Input,
    context_of,
    declared,
    input_digest,
    project_of,
    test_inputs_of,
)
from checks.runtime.mutation import plan_mutations
from checks.runtime.standards_source import (
    LocalSources,
    installed_identity,
    local_sources,
)
from checks.runtime.stream import emit
from checks.runtime.units import (
    Batch,
    Checking,
    ExternalStandards,
    Growing,
    NoLibrarian,
    Observing,
    Opened,
    RepositoryStandards,
    Requests,
    Shipped,
    attributed,
    definitions_in,
    file_ids,
    keyed,
    observed,
    opened,
    refused,
    requests,
    shipped_version,
    test_scopes,
    version_of,
    within,
)
lazy from checks.base.git_index import GitFailure
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.sides import Files, Side
lazy from checks.plan.declaration import (
    Context,
    Definition,
    Mode,
    Tools,
    WholeStep,
)
lazy from checks.plan.host import Clock, NoteFailure, RunRoot, Write
lazy from checks.plan.package import Run
lazy from checks.plan.results import Status
lazy from checks.plan.selection import Project
lazy from checks.plan.units import Wanted
lazy from checks.runtime.git import Repository
lazy from checks.runtime.keying import Declared
lazy from checks.runtime.standards_source import CommandSources

MUTATION_POLICY: Final = "mutation-outcomes-v2"
UNSTORED: Final = "outcomes not shared"
UNFETCHED: Final = (
    "could not fetch recorded outcomes; fix: give this checkout access to"
    " origin's librarian notes"
)


def unkept(project: Path) -> str:
    return (
        f"librarian has no store for {project}, so every check runs and no"
        " pass is recorded; fix: run the checks in a Git checkout with"
        " librarian installed\n"
    )


def unverifiable(project: Path) -> str:
    return (
        f"librarian has no store for {project}, so no pass can be looked up;"
        " fix: install librarian and run `librarian refresh` in the checkout"
    )


def unopened(project: Path, *, failed: KeyingRefused) -> str:
    match failed:
        case InvalidPath() | DuplicatePackage():
            fix = "repair the path or package librarian names"
        case GraphChanged():
            fix = (
                "wait for checkout edits to finish and run `librarian refresh`"
            )
        case IndexBehind() | DependencyBehind():
            fix = "let librarian reindex the files it names"
        case NoIndex() | IndexerMissing() | DependencyUnindexed():
            fix = (
                "build the pinned indexes for the checkout and its dependencies"
            )
        case (
            Unlocked() | Reinstalled() | InterpreterLags() | EnvironmentFailed()
        ):
            fix = "sync the environment with the lock"
        case Miscollected():
            fix = "correct the pytest collection settings"
        case Misdeclared():
            fix = "correct the [tool.librarian] entry it names"
        case _:
            assert_never(failed)
    return f"librarian could not key {project}: {failed}; fix: {fix}"


@final
@stateful
class Host:
    interpreter: str | None
    clock: Clock
    write: Write
    tell: Write
    ceiling: int = CEILING
    profile: RunnerProfile | None = None
    accepted: FrozenOrderedSet[str] = FrozenOrderedSet()
    journal: RunRoot | None = None
    graph: CommandGraph | None = None
    sources: CommandSources | None = None


@final
@stateful
class Session:
    run: Run
    host: Host
    declared: Declared
    repo: Result[Repository, GitFailure]
    durations: Path
    test_inputs: str | None = None
    standards: LocalSources | str | None = None


@final
@stateful
class Remote:
    folder: Path
    mode: Mode
    environment: FrozenOrderedDict[str, str]
    tools: Tools
    tell: Write


@final
@stateful
class State:
    project: Project
    library: Opened | None
    program: execution.Program[Declaration] | None
    errors: FrozenList[str]
    statuses: FrozenList[Status] = field(default_factory=FrozenList)
    written: FrozenList[str] = field(default_factory=FrozenList)
    completed: FrozenList[execution.Completion] = FrozenList()
    audit: PytestRun | None = None
    reached: FrozenList[Reached] = FrozenList()
    coverage: Coverage | None = None
    lasted: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict,
    )
    indexing: Indexing = field(default_factory=Indexing)

    @property
    def plan(self) -> verification.Plan | None:
        return self.program.plan if self.program is not None else None


@final
@record
class FinishedRun:
    verdict: Verdict
    logged: Logged | None = None


@final
@record
class TimedOutRun:
    verdict: Verdict
    logged: Logged


type Ran = FinishedRun | TimedOutRun


@final
@stateful
class Reached:
    name: str
    checking: Checking
    scopes: FrozenList[Scoped]
    kind: Kind
    shipped_version: str | None = None
    manifest: PurePosixPath | None = None
    audit: pytest_audit.Pending | None = None
    local: verification.LocalBinding | None = None


@final
@stateful
class Batching:
    check: Check
    checking: Checking
    jobs: int
    deadline: float | None


def repository_root(session: Session) -> Path | None:
    match session.repo:
        case Ok(found):
            return top(found)
        case _:
            return None


def outside_commit(*, root: Path | None, home: Path) -> str | None:
    if root is None:
        return None
    folder = home.resolve()
    match repository(folder):
        case Ok(found) if top(found).resolve() != root.resolve():
            return resolved(folder, revision="HEAD")
        case _:
            return None


def argument_identity(
    argument: str,
    *,
    root: Path | None,
    shipped: OrderedSequence[str],
) -> tuple[str, str]:
    if root is not None and argument in shipped:
        path = Path(argument)
        if path.is_relative_to(root):
            return "shipped", path.relative_to(root).as_posix()
    return "literal", argument


def arguments_of(check: Check, *, root: Path | None) -> FrozenList[str]:
    match check.run:
        case Command(argv=arguments, cwd=directory, env=env):
            environment = input_digest(
                FrozenList(
                    Input("environment", name, value)
                    for name, value in sorted(env.items())
                )
            )
            tokens = FrozenList(
                token
                for argument in arguments
                for token in argument_identity(
                    argument, root=root, shipped=check.shipped
                )
            )
            return FrozenList((
                *tokens,
                "cwd",
                directory,
                "environment",
                environment,
            ))
        case _ if check.units.tool == "pytest":
            return FrozenList((
                "python",
                "-m",
                "pytest",
                *pytest_audit.ARGUMENTS,
            ))
        case _:
            return FrozenList()


def covered(path: PurePosixPath, /, *, files: Files, side: Side | None) -> bool:
    return files.side(path) == side if side is not None else files.holds(path)


def otherwise_of(session: Session) -> Callable[[Checking], Wanted]:
    def wanted(checking: Checking) -> Wanted:
        return partial(
            covered,
            files=session.run.package.files,
            side=checking.side,
        )

    return wanted


def last_word(text: str) -> str:
    _, _, word = text.rpartition(" ")
    return word


def growing_of(
    session: Session,
    *,
    library: Opened,
    checkings: Iterable[Checking],
) -> Growing:
    named = FrozenOrderedDict(
        (last_word(each.check), each) for each in checkings
    )
    return Growing(
        keys=library.keys,
        part=library.part,
        root=(repository_root(session) or session.run.project).resolve(),
        otherwise=otherwise_of(session),
        by=named.get,
        enforced=library.enforced,
    )


@final
class Checkings:
    def __init__(self, session: Session, *, project: Project) -> None:
        self.session = session
        self.project = project
        self.root = repository_root(session)
        self.versions = session.run.pins.versions()
        tracked = self.root is None or tracks_modes(self.root)
        self.modes = () if tracked else (("filemode", "off"),)

    @cached_property
    def home(self) -> Path:
        return self.session.run.home.resolve()

    def revision(self, check: Check) -> str | None:
        match self.session.standards:
            case LocalSources() as local:
                return local.identity(check)
            case revision:
                return revision

    def pinned(
        self,
        tools: OrderedCollection[str],
        *,
        toolchain: Toolchain,
    ) -> FrozenOrderedDict[str, str]:
        chosen = FrozenList(
            (str(tool), version)
            for tool, version in self.versions.items()
            if tool in tools
        )
        chain = (
            (("toolchain", self.session.declared.toolchain),)
            if toolchain is Toolchain.PINNED
            else ()
        )
        return FrozenOrderedDict((*chosen, *chain, *self.modes))

    def check(self, check: Check) -> Checking:
        tools = self.pinned(check.tools, toolchain=check.options.toolchain)
        policy = (
            (("mutation-policy", MUTATION_POLICY),)
            if check.name == MUTATION
            else ()
        )
        versions = FrozenOrderedDict((*tools.items(), *policy))
        return Checking(
            check=check_name(self.project.language, check=check.name),
            units=check.units,
            execution=self.session.host.profile,
            arguments=arguments_of(check, root=self.root),
            checkers=check.checkers,
            version=version_of(versions, outside=self.revision(check)),
            shipped=(
                Shipped(
                    paths=FrozenList(Path(path) for path in check.shipped),
                    home=self.home,
                    root=self.root,
                )
                if check.shipped
                else None
            ),
            standards_source=ExternalStandards()
            if self.session.standards is not None
            else RepositoryStandards(),
            side=check.side,
            test_inputs=self.session.test_inputs
            if check.name == "test"
            else None,
        )

    def command(self, check: CommandCheck) -> Checking:
        tools = self.pinned(check.tools, toolchain=Toolchain.SYSTEM)
        return Checking(
            check=command_check_name(self.project.language, check=check),
            units=units_of(check),
            execution=self.session.host.profile,
            arguments=FrozenList(argv(check, pins=self.session.run.pins)),
            checkers=FrozenList(),
            version=version_of(tools, outside=None),
        )

    def offered(self) -> Iterator[Checking]:
        mode = self.session.run.selection.mode
        yield from (
            self.check(check)
            for check in self.session.declared.checks
            if not isinstance(check.run, Verdict)
            and (mode == "mutate" or check.name != MUTATION)
        )

    def chosen(self, every: Iterable[Checking]) -> FrozenList[Checking]:
        selection = self.session.run.selection
        checks = self.session.declared.checks
        names = FrozenOrderedSet(
            check_name(self.project.language, check=check.name)
            for check in chosen_checks(selection, checks=checks)
        )
        commands = chosen_command_checks(
            selection,
            command_checks=self.project.command_checks.entries,
        )
        return FrozenList((
            *(each for each in every if each.check in names),
            *(self.command(check) for check in commands),
        ))


def log_of(context: Context, *, name: str) -> Path:
    return context.logs / f"{name}.log"


def logged(log: Path) -> str:
    return log.read_bytes().decode(errors="replace")


def missing_of(context: Context, *, command: Command) -> str | None:
    program, *_ = command.argv
    found = context.tools.locate(
        ProgramLookup(program=program_path(command), environment=command.env),
    )
    return None if found else program


def commanded(
    host: Host,
    *,
    context: Context,
    check: CommandCheck | Check,
    command: Command,
) -> Ran:
    missing = missing_of(context, command=command)
    if missing is not None:
        return FinishedRun(
            verdict=Verdict(
                status=Skipped(
                    reason=Reason(
                        text=f"{missing} not installed",
                        fix=f"install {missing}",
                    ),
                ),
            ),
        )
    log = log_of(context, name=check.name)
    started = host.clock()
    work = process.logged(context.tools, command=command, log=log)
    status = completed(work)
    return FinishedRun(
        verdict=command_verdict(check, status=status, log=logged(log)),
        logged=Logged(log=str(log), seconds=host.clock() - started),
    )


def defer[**P, T: (Verdict, FrozenList[Check], Command | None)](
    step: Callable[P, T],
) -> Callable[P, Effect[T]]:
    @wraps(step)
    def pending(*args: P.args, **kwargs: P.kwargs) -> Effect[T]:
        return blocking.call(partial(step, *args, **kwargs))

    return pending


type OpenTree = Callable[[], AbstractContextManager[TreeRun | Unrunnable]]


@final
@stateful
class Attempt:
    context: Context
    open_tree: OpenTree | None = None
    audit: pytest_audit.Pending | None = None

    @catching(OSError)
    def prepared(self, stack: ExitStack, /) -> Context:
        tree = (
            stack.enter_context(self.open_tree())
            if self.open_tree is not None
            else None
        )
        match tree:
            case EnvironmentFailed():
                return replace(self.context, test_tree=tree)
            case None:
                root = self.context.project
            case _:
                root = Path(tree.root)
        return replace(
            self.context,
            test_tree=tree,
            audit_pytest=self.audit.prepared(root)
            if self.audit is not None
            else None,
        )

    def perform(self, run: WholeStep, /) -> Verdict:
        with ExitStack() as stack:
            match ready := self.prepared(stack):
                case Err(error):
                    reason = Reason(text=str(error))
                    return Verdict(status=Failed(reason=reason))
                case Ok(context):
                    return completed(run(context))
                case _:
                    assert_never(ready)


def stepped(host: Host, *, attempt: Attempt, name: str, run: WholeStep) -> Ran:
    log: Path = log_of(attempt.context, name=name)
    log.touch()
    started = host.clock()
    verdict = attempt.perform(run)
    match verdict.status:
        case Skipped():
            return FinishedRun(verdict=verdict)
        case Passed() | Failed() | Flaky():
            return FinishedRun(
                verdict=explained(verdict, log=logged(log)),
                logged=Logged(log=str(log), seconds=host.clock() - started),
            )
        case _:
            assert_never(verdict.status)


@final
@stateful
class Chosen:
    selected: OrderedSet[str]
    definitions: FrozenList[Definition] = field(default_factory=FrozenList)
    plan_mutations: PlanMutations | None = None
    scopes: FrozenOrderedDict[str, ScopeName] = field(
        default_factory=FrozenOrderedDict,
    )


def executed(
    host: Host,
    *,
    attempt: Attempt,
    check: Check,
    chosen: Chosen,
) -> Ran:
    context = attempt.context
    match check.run:
        case Command() as command:
            placed = replace(
                command,
                env=context.environment | command.env,
                cwd=(context.project / command.cwd).as_posix(),
            )
            return commanded(
                host,
                context=context,
                check=check,
                command=placed,
            )
        case Verdict() as verdict:
            return FinishedRun(verdict=verdict)
        case Whole(run=run):
            ran = stepped(host, attempt=attempt, name=check.name, run=run)
            return replace(
                ran, verdict=unrun_scoped(ran.verdict, scopes=chosen.scopes)
            )
        case PerDefinition(run=run):
            mutation = replace(context, plan_mutations=chosen.plan_mutations)
            return stepped(
                host,
                attempt=replace(attempt, context=mutation),
                name=check.name,
                run=partial(run, definitions=chosen.definitions),
            )
        case step:
            selected = FrozenList(chosen.selected)
            ran = stepped(
                host,
                attempt=attempt,
                name=check.name,
                run=partial(step, selected=selected),
            )
            return replace(
                ran,
                verdict=unrun_scoped(ran.verdict, scopes=chosen.scopes),
            )


def unrun_scoped(
    verdict: Verdict,
    *,
    scopes: OrderedMapping[str, ScopeName],
) -> Verdict:
    return replace(
        verdict,
        duration_by_scope=FrozenOrderedDict(
            (scopes.get(test, test), seconds)
            for test, seconds in verdict.duration_by_scope.items()
        ),
        unrun=FrozenOrderedDict(
            (scopes.get(test, test), reason)
            for test, reason in verdict.unrun.items()
        ),
    )


def pinned_command(
    host: Host,
    *,
    context: Context,
    check: CommandCheck,
) -> Command:
    pinned = context.environment | context.pins.versions()
    path = pinned.get("PATH", "")
    env = (
        pinned
        | FrozenOrderedDict.of({"PATH": f"{host.interpreter}{pathsep}{path}"})
        if host.interpreter
        else pinned
    )
    return Command(
        argv=FrozenList(argv(check, pins=context.pins)),
        env=env,
        cwd=context.project.as_posix(),
    )


@catching(CheckTimeoutError)
def bounded_attempt(attempt: Callable[[], Ran], *, budget: float) -> Ran:
    with bounded(budget):
        return attempt()


def budgeted(
    session: Session,
    *,
    budget: float,
    log: Path,
    attempt: Callable[[], Ran],
) -> Ran:
    started = session.host.clock()
    if budget <= 0:
        told = f"{UNMEASURED}: mutation deadline reached"
        return timed_out(log, seconds=0, told=told)
    opening = measurements.opening_check()
    match found := bounded_attempt(attempt, budget=budget):
        case Err():
            if opening is not None:
                measurements.ended_check(opening, ending="timeout")
            seconds = session.host.clock() - started
            told = timeout_message(
                round(seconds), budget=ceil(budget), log=str(log)
            )
            return timed_out(log, seconds=seconds, told=told)
        case Ok(value=ran):
            if opening is not None and ran.logged is not None:
                measurements.ended_check(opening)
            return ran
        case _:
            assert_never(found)


def timed_out(log: Path, *, seconds: float, told: str) -> TimedOutRun:
    logged = Logged(log=str(log), seconds=seconds)
    noted(log, line=told)
    return TimedOutRun(
        verdict=Verdict(status=Failed(reason=Reason(text=told))),
        logged=logged,
    )


def noted(log: Path, *, line: str) -> None:
    append = f"{line}\n" >> std.files.write(str, mode="append") >> log
    raised(append > runtime.run(core_limit=1))


def timed(session: Session, *, state: State, name: str, ran: Ran) -> State:
    seconds = ran.logged.seconds if ran.logged is not None else None
    status = status_name(ran.verdict.status)
    lasted = lasted_after(
        state.lasted,
        name=name,
        seconds=seconds,
        status=status,
    )
    if lasted is None:
        return state
    durations.remember(session.durations, lasted=lasted)
    return replace(state, lasted=lasted)


def result(
    session: Session,
    *,
    reached: Reached,
    ran: Ran,
    scoped: Scoped,
) -> CheckResult:
    verdict = credited(ran.verdict, scope=scoped.scope)
    status = declared_status(verdict)
    return CheckResult(
        kind=reached.kind,
        language=session.run.package.language,
        check=reached.name,
        scope=scoped.scope,
        keys=scoped.keys,
        decision=(
            LoggedRun(status=status, logged=ran.logged)
            if ran.logged is not None
            else Judged(status=status)
        ),
        findings=FrozenList(verdict.findings),
    )


def changed_inputs(run: Run, *, expected: str | None) -> str | None:
    if expected is None:
        return None
    match test_inputs_of(run):
        case Err(error):
            return error
        case Ok(actual) if actual != expected:
            return "declared test inputs changed during the run; fix: restore them and rerun"
        case _:
            return None


def changed_test_state(
    state: State,
    *,
    reached: Reached,
    before: Opened,
    fresh: Opened,
) -> State | None:
    if reached.manifest is not None and before.keys.codebase.changed(
        fresh.keys.codebase,
        paths=(
            within(before.part, path=CHECKS_TOML),
            within(before.part, path=reached.manifest),
        ),
    ):
        message = "case declaration changed during execution; fix: restore the inputs and rerun"
        return replace(state, errors=state.errors + FrozenList((message,)))
    shipment = reached.shipped_version
    if shipment is not None and shipment != shipped_version(
        reached.checking, keys=fresh.keys
    ):
        message = "shipped test inputs changed during the run; fix: restore them and rerun"
        return replace(state, errors=state.errors + FrozenList((message,)))
    match reached.checking.units.grain:
        case PerCase() | PerTest() if before.keys.codebase.changed(
            fresh.keys.codebase
        ):
            return state
        case _:
            return None


def local_environment(
    environment: OrderedMapping[str, str],
    *,
    profile: RunnerProfile | None,
) -> bool:
    return profile is None and not any(
        name in environment
        for name in (
            "CI",
            "GITHUB_ACTIONS",
            "GITHUB_EVENT_NAME",
            IMPORTED,
            queue_evidence.DIRECTORY,
        )
    )


def local_checkout(session: Session) -> bool:
    return session.run.selection.mode in {
        "run",
        "verify",
    } and local_environment(
        session.run.environment, profile=session.host.profile
    )


def standards_of(session: Session) -> Result[LocalSources | str | None, str]:
    root = repository_root(session)
    if root is None:
        return Ok(None)
    started = session.run
    packaged = started.home == packaged_pins()
    revision = (
        None if packaged else outside_commit(root=root, home=started.home)
    )
    if not packaged and revision is None:
        return Ok(None)
    adapter = started.package.source
    if adapter is None or not local_checkout(session):
        if packaged:
            return Ok(
                installed_identity(root, language=started.package.language)
            )
        return Ok(revision)
    match sources := local_sources(
        started.home,
        languages=started.languages,
        adapter=adapter,
        checks=session.declared.checks,
        command=session.host.sources,
    ):
        case Err(error):
            return Err(
                f"could not identify the local Standards inputs: {error}"
            )
        case _:
            return Ok(sources.value)


def local_process(session: Session) -> ProcessProfile | None:
    if session.run.selection.mode == "run" and local_checkout(session):
        return ProcessProfile(isolation=Isolation.NAMESPACES)
    return None


def installation_scope(check: Check, *, session: Session) -> InstallationScope:
    if (
        check.name == "test"
        and check.options.workspace is Workspace.TRACKED_TREE
        and session.run.package.language == "python"
        and session.run.selection.mode == "run"
        and local_checkout(session)
    ):
        return InstallationScope.CHECKOUT
    return InstallationScope.RUN


def local_scan(
    check: Check,
    *,
    session: Session,
    state: State,
) -> verification.LocalCheck | None:
    name = check_name(session.run.package.language, check=check.name)
    if check.validate is None or not local_checkout(session):
        return None
    match state.library, state.program, state.project.context.snapshot:
        case Opened(), execution.Program() as program, Ok():
            pass
        case _:
            return None
    match program.plan.checks.get(name):
        case [planned] if planned.key is None and (
            isinstance(check.run, Whole)
            or isinstance(check.units.grain, PerRule)
        ):
            return verification.LocalCheck(name)
        case _:
            return None


def local_bindings(
    session: Session,
    *,
    state: State,
) -> OrderedMapping[str, verification.LocalBinding]:
    if state.program is None:
        return verification.NO_LOCAL_BINDINGS
    plan = state.program.plan

    def validated(check: Declaration) -> verification.LocalBinding | None:
        match check:
            case Check() if check.validate is not None:
                pass
            case _:
                return None
        local = local_scan(check, session=session, state=state)
        if local is None:
            return None
        scopes = plan.checks.get(local, FrozenList())
        selected = (
            FrozenList(file_ids(scopes, part=plan.part))
            if isinstance(check.units.grain, PerRule)
            else FrozenList[str]()
        )
        work = check.validate(
            replace(state.project.context, local=local), selected=selected
        )
        return completed(work)

    return FrozenOrderedDict(
        (name, binding)
        for name, check in state.program.checks.items()
        if (binding := validated(check)) is not None
    )


def rechecked(
    state: State,
    keys: Keys,
    /,
    *,
    session: Session,
) -> execution.Rechecked[State]:
    commit = Commit(resolved(session.run.project, revision="HEAD") or "")
    match state.library, state.program:
        case Opened() as before, execution.Program() as program:
            pass
        case _:
            return execution.Rechecked(
                state=state, requests=None, commit=commit
            )
    fresh = replace(before, keys=keys)
    updated = replace(state, library=fresh)
    if message := changed_inputs(session.run, expected=session.test_inputs):
        _ = session.host.tell(f"{message}\n")
        failed = replace(updated, errors=state.errors + FrozenList((message,)))
        return execution.Rechecked(state=failed, requests=None, commit=commit)
    for reached in state.reached:
        if changed := changed_test_state(
            updated, reached=reached, before=before, fresh=fresh
        ):
            return execution.Rechecked(
                state=changed, requests=None, commit=commit
            )
    match sources := standards_of(session):
        case Err(error):
            _ = session.host.tell(f"{error}\n")
            unavailable = replace(
                updated, errors=updated.errors + FrozenList((error,))
            )
            return execution.Rechecked(
                state=unavailable, requests=None, commit=commit
            )
        case _:
            current = replace(session, standards=sources.value)
    chosen = inputs_of(
        current,
        project=state.project,
        library=fresh,
        declarations=program.checks,
    )
    return execution.Rechecked(
        state=replace(updated, errors=updated.errors + chosen.unknown),
        requests=None if chosen.unknown else chosen.known,
        commit=commit,
        local=local_bindings(session, state=updated),
    )


def indexed(session: Session, *, before: Indexing, started: float) -> Indexing:
    return Indexing(
        refreshes=before.refreshes + 1,
        seconds=before.seconds + session.host.clock() - started,
    )


def reported(
    session: Session,
    *,
    state: State,
    results: OrderedSequence[CheckResult],
) -> State:
    for told in results:
        emit(session.host.write, record=check_line(told))
    return replace(
        state,
        statuses=state.statuses
        + FrozenList(status_of(told.decision) for told in results),
    )


def concluded(
    session: Session,
    *,
    state: State,
    reached: Reached,
    ran: Ran,
) -> State:
    charged = charged_of(state, reached=reached, ran=ran)
    results = FrozenList(
        result(session, reached=reached, ran=charged, scoped=scoped)
        for scoped in reached.scopes
    )
    measurements.checked(
        kind=reached.kind,
        check=reached.name,
        scopes=reached.scopes,
        verdict=charged.verdict,
    )
    told = reported(
        session,
        state=timed(session, state=state, name=reached.name, ran=charged),
        results=results,
    )
    if counts := charged.verdict.survivors:
        measurements.write(session.run, repo=session.repo, survivors=counts)
    if state.library is None:
        return told
    answers = observed(
        observing(reached, verdict=charged.verdict), part=state.library.part
    )
    completed = FrozenList(
        execution.Completion(
            scope=each.scope,
            local=reached.local,
            outcome=answers.get(each.scope)
            if isinstance(each.decision, LoggedRun)
            and each.scope not in charged.verdict.unrun
            else None,
        )
        for each in results
    )
    return replace(
        told,
        completed=told.completed + completed,
        reached=told.reached + FrozenList((reached,)),
        audit=reached.audit.result() if reached.audit is not None else None,
    )


def observing(
    reached: Reached,
    *,
    verdict: Verdict,
) -> Observing:
    return Observing(
        grain=reached.checking.units.grain,
        verdict=verdict,
        ran=FrozenList(stale_in(reached.scopes)),
    )


def charged_of(state: State, *, reached: Reached, ran: Ran) -> Ran:
    match state.library:
        case Opened(keys=keys, part=part):
            attribution = observing(reached, verdict=ran.verdict)
            return replace(
                ran, verdict=attributed(attribution, keys=keys, part=part)
            )
        case _:
            return ran


def stale_in(scopes: Iterable[Scoped]) -> Iterator[verification.Planned]:
    yield from (scoped.keyed for scoped in scopes if scoped.keyed is not None)


def chosen_of(
    check: Check,
    *,
    state: State,
    scopes: OrderedSequence[Scoped],
) -> Chosen:
    match check.units.grain, state.library:
        case PerCase() | PerTest(), Opened(part=part):
            named = test_scopes(stale_in(scopes), part=part)
            return Chosen(
                selected=FrozenOrderedSet(named),
                scopes=FrozenOrderedDict.of(named),
            )
        case PerRule(), Opened(part=part):
            return Chosen(selected=file_ids(stale_in(scopes), part=part))
        case PerCase() | PerTest() | PerRule(), _:
            return Chosen(selected=FrozenOrderedSet())
        case PerMutant(), Opened(part=part) as library:
            found = FrozenList(stale_in(scopes))
            return Chosen(
                selected=FrozenOrderedSet(),
                definitions=FrozenList(definitions_in(found, part=part)),
                plan_mutations=partial(
                    plan_mutations,
                    library=library,
                    commit=resolved(
                        state.project.context.project, revision="HEAD"
                    )
                    or "",
                    scopes=found,
                ),
            )
        case _:
            return Chosen(selected=FrozenOrderedSet(state.project.members))


def budget_for(
    session: Session,
    *,
    state: State,
    check: Check,
    chosen: Chosen,
    jobs: int,
) -> int:
    match check.run:
        case PerDefinition():
            work = sum(
                estimated_work(definition, name=check.name, lasted=state.lasted)
                for definition in chosen.definitions
            )
            return max(MUTATION_BATCH_SECONDS, scaled_budget(work, jobs=jobs))
        case _:
            return budget_of(
                state.lasted.get(check.name), ceiling=session.host.ceiling
            )


def duration_name(name: str, *, definition: Definition) -> str:
    return f"{name} {definition.scope}"


def estimated_work(
    definition: Definition,
    *,
    name: str,
    lasted: OrderedMapping[str, int],
) -> int:
    measured = lasted.get(
        duration_name(name, definition=definition),
        definition.lines() * LINE_SECONDS,
    )
    return max(measured, 1)


def checked(
    state: State,
    planned: Planned[Check],
    *,
    session: Session,
) -> State:
    if session.run.selection.mode == "queue" and state.errors:
        return state
    check = planned.declared
    told = reported(session, state=state, results=planned.results)
    scopes = planned.scopes
    if not scopes:
        return told
    checkings = Checkings(session, project=state.project)
    checking = checkings.check(check)
    claim = (
        workers(session.run.environment).expand()
        if check.options.jobs is JobAllocation.SHARED
        else nullcontext(1)
    )
    with claim as jobs:
        deadline = (
            session.host.clock() + session.host.ceiling
            if isinstance(check.run, PerDefinition)
            else None
        )
        batching = Batching(
            check=check,
            checking=checking,
            jobs=jobs,
            deadline=deadline,
        )
        batches = batches_of(
            check,
            state=told,
            scopes=scopes,
            room=batch_room(session.host.ceiling, jobs=jobs),
        )
        return reduce(
            partial(batch_checked, session=session, batching=batching),
            batches,
            told,
        )


def test_shipment(checking: Checking, *, library: Opened | None) -> str | None:
    match checking.units.grain, library:
        case PerCase() | PerTest(), Opened(keys=keys) if (
            checking.shipped is not None
        ):
            return shipped_version(checking, keys=keys)
        case _:
            return None


def batch_context(
    state: State,
    *,
    scopes: OrderedSequence[Scoped],
    session: Session,
    batching: Batching,
) -> Attempt:
    pending = FrozenList(stale_in(scopes))
    audit = (
        pytest_audit.pending(
            state.library,
            planned=pending,
            directory=session.run.logs,
            run=state.project.context.tools.run,
        )
        if session.run.selection.mode in {"run", "queue"}
        else None
    )
    context = replace(
        state.project.context,
        jobs=batching.jobs,
        local=local_scan(batching.check, session=session, state=state),
        process=local_process(session)
        if state.library is not None and state.program is not None
        else None,
        test_environment=declared_test_environment(session.run)
        if batching.check.name in {"test", MUTATION}
        else FrozenOrderedDict(),
    )
    return Attempt(
        context=context,
        audit=audit,
        open_tree=partial(
            state.library.keys.tree_run,
            installation=installation_scope(batching.check, session=session),
        )
        if state.library is not None
        and batching.check.options.workspace is Workspace.TRACKED_TREE
        else None,
    )


def batch_checked(
    state: State,
    scopes: OrderedSequence[Scoped],
    *,
    session: Session,
    batching: Batching,
) -> State:
    check, jobs = batching.check, batching.jobs
    attempt = batch_context(
        state, scopes=scopes, session=session, batching=batching
    )
    chosen = chosen_of(check, state=state, scopes=scopes)
    budget = budget_for(
        session, state=state, check=check, chosen=chosen, jobs=jobs
    )
    deadline = batching.deadline
    remaining = (
        deadline - session.host.clock() if deadline is not None else budget
    )
    shipment = test_shipment(batching.checking, library=state.library)
    ran = budgeted(
        session,
        budget=min(budget, remaining),
        log=log_of(attempt.context, name=check.name),
        attempt=partial(
            executed,
            session.host,
            attempt=attempt,
            check=check,
            chosen=chosen,
        ),
    )
    match ran:
        case TimedOutRun() if len(scopes) > 1 and remaining > budget:
            measurements.checked(
                kind="check",
                check=check.name,
                scopes=scopes,
                verdict=ran.verdict,
            )
            middle = len(scopes) // 2
            first = batch_checked(
                state,
                FrozenList(scopes[:middle]),
                session=session,
                batching=batching,
            )
            return batch_checked(
                first,
                FrozenList(scopes[middle:]),
                session=session,
                batching=batching,
            )
        case _:
            pass
    reached = Reached(
        name=check.name,
        checking=batching.checking,
        scopes=FrozenList(scopes),
        kind="check",
        shipped_version=shipment,
        local=ran.verdict.local
        if attempt.context.local is not None
        and isinstance(ran, FinishedRun)
        and not ran.verdict.unrun
        else None,
        audit=attempt.audit
        if isinstance(ran, FinishedRun) and not ran.verdict.unrun
        else None,
    )
    tracked = (
        mutation_timed(
            session, state=state, batching=batching, chosen=chosen, ran=ran
        )
        if deadline is not None
        else state
    )
    return concluded(session, state=tracked, reached=reached, ran=ran)


def declared_test_environment(run: Run) -> FrozenOrderedDict[str, str]:
    environment = run.environment
    fixtures = (*run.test_file_variables, *run.test_trees)
    return FrozenOrderedDict((
        *(
            (name, value)
            for name in run.test_env
            if (value := environment.get(name)) is not None
        ),
        *(
            (name, str(run.project / value))
            for name in fixtures
            if (value := environment.get(name)) is not None
        ),
    ))


def mutation_timed(
    session: Session,
    *,
    state: State,
    batching: Batching,
    chosen: Chosen,
    ran: Ran,
) -> State:
    verdict = ran.verdict
    logged = ran.logged
    if logged is None:
        return state
    match ran:
        case TimedOutRun():
            return state
        case _:
            pass
    if not chosen.definitions:
        return state
    reported = verdict.duration_by_scope
    estimate = isinstance(verdict.status, Passed) and not (
        isinstance(batching.check.run, PerDefinition)
        and batching.check.run.mutation_selection is MutationPrecision.EXACT
    )
    total = sum(definition.lines() for definition in chosen.definitions)
    elapsed = logged.seconds * min(batching.jobs, len(chosen.definitions))
    measured = FrozenOrderedDict(
        (
            duration_name(batching.check.name, definition=definition),
            reported.get(
                definition.scope, ceil(elapsed * definition.lines() / total)
            ),
        )
        for definition in chosen.definitions
        if definition.scope not in verdict.unrun
        and (definition.scope in reported or estimate)
    )
    if not measured:
        return state
    lasted = state.lasted | measured
    durations.remember(session.durations, lasted=lasted)
    return replace(state, lasted=lasted)


def batches_of(
    check: Check,
    *,
    state: State,
    scopes: OrderedSequence[Scoped],
    room: int,
) -> Iterator[FrozenList[Scoped]]:
    match check.run, state.library:
        case PerDefinition(), Opened(part=part):
            return batched(
                (
                    (
                        scoped,
                        sum(
                            estimated_work(
                                each,
                                name=check.name,
                                lasted=state.lasted,
                            )
                            for each in definitions_in(
                                stale_in((scoped,)),
                                part=part,
                            )
                        ),
                    )
                    for scoped in scopes
                ),
                room=room,
            )
        case _:
            return iter((FrozenList(scopes),))


def command_checked(
    state: State,
    planned: Planned[CommandCheck],
    *,
    session: Session,
) -> State:
    check = planned.declared
    if state.errors and (
        check.manifest is not None or session.run.selection.mode == "queue"
    ):
        return state
    project = state.project
    told = reported(session, state=state, results=planned.results)
    scopes = planned.scopes
    if not scopes:
        return told
    checkings = Checkings(session, project=project)
    checking = checkings.command(check)
    command = pinned_command(session.host, context=project.context, check=check)
    budget = budget_of(
        told.lasted.get(check.name), ceiling=session.host.ceiling
    )
    ran = budgeted(
        session,
        budget=budget,
        log=log_of(project.context, name=check.name),
        attempt=partial(
            commanded,
            session.host,
            context=project.context,
            check=check,
            command=command,
        ),
    )
    reached = Reached(
        name=check.name,
        checking=checking,
        scopes=scopes,
        kind="command",
        manifest=check.manifest,
    )
    return concluded(session, state=told, reached=reached, ran=ran)


def through(session: Session, *, state: State) -> State:
    return measurements.traced(
        partial(executed_checks, session, state=state),
        run=session.run,
        repo=session.repo,
        status_of=state_status,
    )


def state_status(state: State) -> RunStatus:
    return run_status(state.statuses, errors=state.errors)


def unrecorded(session: Session, *, state: State) -> State:
    planned = plan(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
        evidence=None,
    )
    after_checks = reduce(
        partial(checked, session=session), planned.checks, state
    )
    return reduce(
        partial(command_checked, session=session),
        planned.command_checks,
        after_checks,
    )


def presented(
    state: State,
    selection: execution.Selection[Declaration],
    /,
    *,
    session: Session,
    library: Opened,
) -> State:
    match check := selection.check:
        case Check(run=Verdict() as verdict):
            results = declared_check(
                state.project, check=check, verdict=verdict
            ).results
        case _:
            results = settled_results(
                selection,
                part=library.part,
                language=state.project.language,
            )
    return reported(session, state=state, results=results)


def executed_selection(
    state: State,
    selection: execution.Selection[Declaration],
    /,
    *,
    session: Session,
) -> Reply[State]:
    scopes = FrozenList(Scoped(keyed=item) for item in selection.pending)
    match check := selection.check:
        case Check():
            done = checked(
                state,
                Planned(declared=check, scopes=scopes, results=FrozenList()),
                session=session,
            )
        case CommandCheck():
            done = command_checked(
                state,
                Planned(declared=check, scopes=scopes, results=FrozenList()),
                session=session,
            )
        case _:
            assert_never(check)
    return Reply(
        state=replace(done, completed=FrozenList(), audit=None),
        completed=done.completed,
        audit=done.audit,
    )


def executed_checks(session: Session, *, state: State) -> State:
    match state.library, state.program:
        case Opened() as library, execution.Program() as program:
            pass
        case _:
            return unrecorded(session, state=state)
    store = (
        private_outcomes(session.repo.value, name=session.run.logs.parent.name)
        if session.run.selection.mode == "queue"
        and isinstance(session.repo, Ok)
        else None
    )
    run = Checks(keys=library.keys, clock=session.host.clock).execute(
        program,
        initial=state,
        driver=Driver[Declaration, State](
            present=partial(presented, session=session, library=library),
            execute=partial(executed_selection, session=session),
            recheck=partial(rechecked, session=session),
        ),
        store=store,
    )
    previous = run.state.indexing
    indexing = (
        Indexing(
            refreshes=previous.refreshes + 1,
            seconds=previous.seconds + run.refresh_seconds,
        )
        if run.refresh_seconds is not None
        else previous
    )
    errors = (
        FrozenList(map(refused, run.refusals))
        if state_status(run.state) == "passed"
        else run.state.errors
    )
    return replace(
        run.state,
        written=FrozenList(run.written),
        coverage=run.coverage,
        indexing=indexing,
        errors=errors,
    )


def complained(
    tell: Write,
    *,
    failed: NoteFailure | None,
    prefix: str = "",
) -> None:
    if failed is None:
        return
    _ = tell(f"{prefix}{failed.operation} failed: {failed.diagnostic}\n")


def unshared(repo: Repository, *, remote: Remote) -> int:
    failed = notes.notes_shared(repo, environment=remote.environment)
    complained(remote.tell, failed=failed, prefix=f"{UNSTORED}: ")
    return 2 if failed is not None else 0


class Conclude(Protocol):
    def __call__(self, *, unfetched: NoteFailure | None) -> int: ...


class Sharing(Enum):
    ALLOWED = auto()
    LOCAL_ONLY = auto()


def synced(
    remote: Remote,
    *,
    launch: Conclude,
    share: Sharing = Sharing.ALLOWED,
) -> int:
    match repository(remote.folder):
        case Err():
            return launch(unfetched=None)
        case found:
            repo = found.value
    failed = notes.notes_fetched(repo, environment=remote.environment)
    complained(remote.tell, failed=failed)
    status = launch(unfetched=failed)
    if remote.mode == "verify" or share is Sharing.LOCAL_ONLY:
        return status
    return max(status, unshared(repo, remote=remote))


def unread(unfetched: NoteFailure | None, *, run: Run) -> FrozenList[str]:
    if run.selection.mode not in {"queue", "verify"} or unfetched is None:
        return FrozenList()
    return FrozenList((UNFETCHED,))


def finished(session: Session, *, state: State) -> int:
    status = state_status(state)
    if (
        status == "passed"
        and session.run.selection.mode in {"run", "queue"}
        and session.host.journal is not None
    ):
        journal = session.host.journal
        if state.coverage is not None:
            librarian.shell.execution.record(
                Step(
                    project=session.run.project.as_posix(),
                    stage=session.run.selection.stage,
                ),
                run=journal.run,
                folder=journal.temp,
                coverage=state.coverage,
            )
    if (
        status == "passed"
        and session.run.selection.mode == "queue"
        and session.run.environment.get(queue_evidence.DIRECTORY)
    ):
        queue_evidence.write_keys(
            queue_evidence.part_file(
                session.run.logs.parent, project=session.run.project
            ),
            commit=session.run.environment.get("GITHUB_SHA", ""),
            keys=state.written,
        )
    emit(
        session.host.write,
        record=RunResult(
            status=status,
            errors=FrozenList(state.errors),
            logs=str(session.run.logs),
            indexing=state.indexing,
        ),
    )
    return exit_code(status)


def surveyed(
    session: Session,
    *,
    state: State,
    proof: verification.Verify,
) -> Plan:
    if state.errors:
        return Plan(errors=state.errors)
    match state.library, state.program:
        case Opened() as library, execution.Program() as program:
            inspected = Checks(keys=library.keys).verify(program, proof=proof)
            if inspected.refusals:
                return Plan(errors=FrozenList(map(refused, inspected.refusals)))
            evidence = Evidence(
                part=library.part,
                selections=FrozenOrderedDict(
                    (item.name, item) for item in inspected.selections
                ),
            )
        case _:
            return Plan(errors=FrozenList((unverifiable(session.run.project),)))
    return plan(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
        evidence=evidence,
    )


def verified(session: Session, *, state: State) -> int:
    accepted = session.host.accepted
    local = (
        local_bindings(session, state=state)
        if accepted
        else verification.NO_LOCAL_BINDINGS
    )
    proof = verification.Verify(
        executions=accepted,
        local=FrozenOrderedDict.of(local),
    )
    planned = surveyed(session, state=state, proof=proof)
    journal = session.host.journal
    if accepted and journal is not None and state.plan is not None:
        receipts.write_expected(
            receipts.projection(journal.temp, project=session.run.project),
            coverage=state.plan.coverage(local=proof.local),
            audited=state.plan.audited_keys(),
        )
    every = (*planned.checks, *planned.command_checks)
    results = FrozenList(result for check in every for result in check.results)
    language = session.run.package.language
    for line in (
        *planned.errors,
        *(
            line
            for check in every
            for line in unproven(language, planned=check)
        ),
    ):
        _ = session.host.tell(f"{line}\n")
    checked = replace(state, errors=planned.errors)
    return finished(
        session,
        state=reported(session, state=checked, results=results),
    )


def carried(session: Session, *, state: State) -> State:
    if errors := state.errors + selection_errors(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
    ):
        return replace(state, errors=errors)
    return through(session, state=state)


def library_of(
    started: Run,
    *,
    graph: CommandGraph | None,
    repo: Result[Repository, GitFailure],
) -> Opened | NoLibrarian | str:
    project = started.project
    match repo:
        case Ok(found):
            match opened(
                project,
                root=top(found),
                graph=graph,
                environment=started.environment,
            ):
                case Opened() | NoLibrarian() as library:
                    return library
                case failed:
                    return unopened(started.project, failed=failed)
        case _:
            return NoLibrarian(project=project)


def inputs_of(
    session: Session,
    *,
    project: Project,
    library: Opened,
    declarations: OrderedMapping[str, Declaration],
) -> Requests:
    checkings = Checkings(session, project=project)
    every = FrozenList(checkings.offered())
    selected = checkings.chosen(every)
    chosen = requests(
        selected,
        growing=growing_of(session, library=library, checkings=every),
    )

    def request_for(
        name: str,
        check: Declaration,
    ) -> verification.Request | None:
        match check:
            case Check(run=Verdict()):
                return FrozenList()
            case _:
                return chosen.known.get(name)

    return replace(
        chosen,
        known=FrozenOrderedDict(
            (name, request)
            for name, check in declarations.items()
            if (request := request_for(name, check)) is not None
        ),
    )


def bindings(
    session: Session,
    *,
    project: Project,
) -> Result[FrozenOrderedDict[str, Declaration], FrozenList[str]]:
    selection = session.run.selection
    offered = FrozenList[Declaration]((
        *session.declared.checks,
        *project.command_checks.entries,
    ))
    names = (declared_name(project.language, check=check) for check in offered)
    if repeated := duplicates(names, at_most=1):
        return Err(
            FrozenList(
                f"duplicate check definition: {name}" for name in repeated
            )
        )
    selected = FrozenList[Declaration]((
        *chosen_checks(selection, checks=session.declared.checks),
        *chosen_command_checks(
            selection, command_checks=project.command_checks.entries
        ),
    ))
    return Ok(
        FrozenOrderedDict(
            (declared_name(project.language, check=check), check)
            for check in selected
        )
    )


def definitions(
    declarations: OrderedMapping[str, Declaration],
    *,
    selected: Requests,
) -> OrderedMapping[str, execution.Definition[Declaration]]:
    return FrozenOrderedDict(
        (name, execution.Definition[Declaration](check=check, request=request))
        for name, check in declarations.items()
        if (request := selected.known.get(name)) is not None
    )


def initial(
    session: Session,
    *,
    project: Project,
    errors: OrderedSequence[str],
) -> State:
    match defined := bindings(session, project=project):
        case Err(problems):
            return State(
                project=project,
                library=None,
                program=None,
                errors=FrozenList((*errors, *problems)),
            )
        case Ok(named):
            return bound_state(
                session, project=project, errors=errors, named=named
            )
        case _:
            assert_never(defined)


def bound_state(
    session: Session,
    *,
    project: Project,
    errors: OrderedSequence[str],
    named: OrderedMapping[str, Declaration],
) -> State:
    started = session.run
    mode = started.selection.mode
    lasted = durations.remembered(session.durations)
    opening = session.host.clock()
    found = library_of(started, repo=session.repo, graph=session.host.graph)
    indexing = indexed(session, before=Indexing(), started=opening)
    match found:
        case Opened() as opened_library:
            profile = session.host.profile
            library = (
                replace(opened_library, enforced=FrozenOrderedSet((profile,)))
                if profile is not None
                else opened_library
            )
            selected = inputs_of(
                session, project=project, library=library, declarations=named
            )
            program = Checks(keys=library.keys).prepare(
                definitions(named, selected=selected),
                part=library.part,
                enforced=library.enforced,
            )
            return State(
                project=project,
                library=library,
                program=program,
                errors=FrozenList((
                    *errors,
                    *selected.unknown,
                    *map(refused, program.plan.refusals),
                )),
                lasted=lasted,
                indexing=indexing,
            )
        case NoLibrarian() if mode not in {"verify", "queue"}:
            _ = session.host.tell(unkept(started.project))
            return State(
                project=project,
                library=None,
                program=None,
                errors=FrozenList(errors),
                lasted=lasted,
            )
        case NoLibrarian():
            failed = unverifiable(started.project)
        case failed:
            pass
    return State(
        project=project,
        library=None,
        program=None,
        errors=FrozenList((*errors, failed)),
        lasted=lasted,
    )


@final
@stateful
class Prepared:
    session: Session
    project: Project
    input_error: str | None


def prepared(started: Run, *, host: Host) -> Prepared:
    repo = repository(started.project)
    context = context_of(started)
    offered = declared(started, context=context)
    selected = chosen_checks(started.selection, checks=offered.checks)
    inputs = (
        test_inputs_of(started)
        if any(check.name == "test" for check in selected)
        else Ok(None)
    )
    session = Session(
        run=started,
        host=host,
        declared=offered,
        repo=repo,
        durations=durations.location(repo, run=started),
        test_inputs=inputs.value if isinstance(inputs, Ok) else None,
    )
    source = standards_of(session)
    return Prepared(
        session=replace(session, standards=source.value)
        if isinstance(source, Ok)
        else session,
        project=project_of(started, context=context),
        input_error=next(
            (item.error for item in (inputs, source) if isinstance(item, Err)),
            None,
        ),
    )


def aggregate_mutations(
    session: Session,
    *,
    project: Project,
    library: Opened,
) -> Batch:
    selection = replace(session.run.selection, mode="mutate")
    mutation = replace(
        session, run=replace(session.run, selection=selection), test_inputs=None
    )
    checkings = Checkings(mutation, project=project)
    every = FrozenList(checkings.offered())
    return keyed(
        checkings.chosen(every),
        growing=growing_of(mutation, library=library, checkings=every),
    )


@final
@record
class PlanKeys:
    verification: FrozenOrderedSet[str]
    mutations: FrozenOrderedSet[str]
    coverage: Coverage
    audited: FrozenOrderedSet[str]


def plan_keys(
    started: Run,
    *,
    host: Host,
) -> Result[PlanKeys, FrozenList[str]]:
    found = prepared(started, host=host)
    session, project = found.session, found.project
    snapshot = project.context.snapshot
    git_error = snapshot.error.message if isinstance(snapshot, Err) else None
    declared = selection_errors(
        started.selection, project=project, checks=session.declared.checks
    )
    errors = declared + FrozenList(
        error for error in (found.input_error, git_error) if error is not None
    )
    if errors:
        return Err(errors)
    state = initial(session, project=project, errors=errors)
    if state.errors:
        return Err(state.errors)
    match state.library, state.plan:
        case Opened() as library, verification.Plan() as work:
            pass
        case _:
            return Err(FrozenList((unverifiable(started.project),)))
    mutations = aggregate_mutations(session, project=project, library=library)
    if mutations.unknown:
        return Err(mutations.unknown)
    plan = PlanKeys(
        verification=FrozenOrderedSet(work.keys()),
        coverage=work.coverage(),
        audited=FrozenOrderedSet(work.audited_keys()),
        mutations=FrozenOrderedSet(mutations.plan.keys()),
    )
    return Ok(plan)


def run(
    started: Run,
    *,
    host: Host,
    unfetched: NoteFailure | None = None,
) -> int:
    return run_prepared(prepared(started, host=host), unfetched=unfetched)


def run_prepared(found: Prepared, *, unfetched: NoteFailure | None) -> int:
    session, project = found.session, found.project
    started = session.run
    unread_errors = unread(unfetched, run=started)
    snapshot = project.context.snapshot
    errors = (
        unread_errors + FrozenList((snapshot.error.message,))
        if started.selection.mode == "queue" and isinstance(snapshot, Err)
        else unread_errors
    )
    if found.input_error is not None:
        _ = session.host.tell(f"{found.input_error}\n")
        return finished(
            session,
            state=State(
                project=project,
                library=None,
                program=None,
                errors=errors + FrozenList((found.input_error,)),
            ),
        )
    state = initial(session, project=project, errors=errors)
    if started.selection.mode != "verify":
        return finished(session, state=carried(session, state=state))
    return verified(session, state=state)
