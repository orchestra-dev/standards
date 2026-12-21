from contextlib import ExitStack, nullcontext
from dataclasses import field, replace
from enum import Enum, auto
from functools import partial, reduce, wraps
from itertools import chain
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

import std.files
from librarian.core import outcomes
from librarian.core.collection import Miscollected
from librarian.core.declarations import Misdeclared
from librarian.core.dependencies import (
    DependencyBehind,
    DependencyUnindexed,
    Reinstalled,
)
from librarian.core.hermetic import EnvironmentFailed
from librarian.core.keys import (
    GraphChanged,
    IndexBehind,
    IndexerMissing,
    InterpreterLags,
    NoIndex,
    Unlocked,
)
from librarian.core.packages import DuplicatePackage
from librarian.core.tree import InvalidPath
from librarian.shell.infrastructure.notes import Outcomes
from std import blocking, runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedCollection,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.effect import Effect
from std.record import record, stateful
from std.result import Err, Ok, Result, catching, raised
lazy from librarian.core.hermetic import RunnerProfile, TreeRun, Unrunnable
lazy from librarian.core.keys import KeyingRefused

from checks.base.values import (
    Failed,
    Flaky,
    Passed,
    Reason,
    ScopeName,
    Skipped,
    Verdict,
    status_name,
)
from checks.plan.budget import (
    CEILING,
    LINE_SECONDS,
    MUTATION_BATCH_SECONDS,
    UNMEASURED,
    OverBudgetError,
    batch_room,
    batched,
    budget_of,
    lasted_after,
    measured_seconds,
    over_budget,
    overrun,
    scaled_budget,
    unit_limit,
)
from checks.plan.command_checks import (
    CHECKS_TOML,
    argv,
    command_verdict,
    units_of,
)
from checks.plan.declaration import (
    Command,
    JobAllocation,
    MutationPrecision,
    PerDefinition,
    ProgramLookup,
    Timing,
    Toolchain,
    Whole,
    Workspace,
    program_path,
)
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
    Plan,
    check_name,
    chosen_checks,
    chosen_command_checks,
    command_check_name,
    credited,
    declared_status,
    plan,
    planned_check,
    planned_command_check,
    running,
    selection_errors,
    unproven,
)
from checks.plan.stream import Indexing, RunResult, check_line
from checks.plan.units import PerCase, PerMutant, PerRule, PerTest, Standing
from checks.plan.verdicts import explained
from checks.runtime import (
    durations,
    measurements,
    notes,
    pool,
    process,
    pytest_audit,
    queue_evidence,
    receipts,
)
from checks.runtime.adapters import completed
from checks.runtime.budget import bounded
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
from checks.runtime.standards_source import installed_identity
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
    Shipped,
    attributed,
    definitions_in,
    file_ids,
    keyed,
    observe,
    observed,
    opened,
    recalled,
    refreshed,
    shipped_version,
    standings,
    test_scopes,
    version_of,
    within,
)
lazy from checks.base.git_index import GitFailure
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.sides import Files, Side
lazy from checks.plan.command_checks import CommandCheck
lazy from checks.plan.declaration import (
    Check,
    Context,
    Definition,
    Tools,
    WholeStep,
)
lazy from checks.plan.host import Clock, NoteFailure, Write
lazy from checks.plan.package import Run
lazy from checks.plan.results import Status
lazy from checks.plan.selection import Mode, Project, Scoped
lazy from checks.plan.units import Keyed, Wanted
lazy from checks.runtime.git import Repository
lazy from checks.runtime.keying import Declared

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
    return (
        f"librarian could not key {project}: {failed}; fix: {fix},"
        " then run the checks again"
    )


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
    journal: Path | None = None


@final
@stateful
class Session:
    run: Run
    host: Host
    declared: Declared
    repo: Result[Repository, GitFailure]
    durations: Path
    test_inputs: str | None = None
    installed_standards: str | None = None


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
    units: FrozenOrderedDict[str, FrozenList[Keyed]]
    errors: FrozenList[str]
    statuses: FrozenList[Status] = field(default_factory=FrozenList)
    written: FrozenList[str] = field(default_factory=FrozenList)
    completed: FrozenOrderedSet[tuple[str, str]] = FrozenOrderedSet()
    lasted: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict,
    )
    indexing: Indexing = field(default_factory=Indexing)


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


def pinned(
    tools: OrderedCollection[str],
    *,
    session: Session,
    toolchain: Toolchain,
) -> FrozenOrderedDict[str, str]:
    chosen = FrozenList(
        (str(tool), version)
        for tool, version in session.run.pins.versions().items()
        if tool in tools
    )
    chain = (
        (("toolchain", session.declared.toolchain),)
        if toolchain is Toolchain.PINNED
        else ()
    )
    root = repository_root(session)
    tracked = root is None or tracks_modes(root)
    modes = () if tracked else (("filemode", "off"),)
    return FrozenOrderedDict((*chosen, *chain, *modes))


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


def checking_of(check: Check, *, session: Session, language: str) -> Checking:
    standards: Path = session.run.home
    home = standards.resolve()
    root = repository_root(session)
    outside = session.installed_standards
    revision = (
        outside if outside is not None else outside_commit(root=root, home=home)
    )
    tools = pinned(
        check.tools, session=session, toolchain=check.options.toolchain
    )
    policy = (
        (("mutation-policy", MUTATION_POLICY),)
        if check.name == MUTATION
        else ()
    )
    versions = FrozenOrderedDict((*tools.items(), *policy))
    return Checking(
        check=check_name(language, check=check.name),
        units=check.units,
        execution=session.host.profile,
        arguments=arguments_of(check, root=root),
        checkers=check.checkers,
        version=version_of(versions, outside=revision),
        shipped=(
            Shipped(
                paths=FrozenList(Path(path) for path in check.shipped),
                home=home,
                root=root,
            )
            if check.shipped
            else None
        ),
        standards_source=ExternalStandards()
        if revision is not None
        else RepositoryStandards(),
        side=check.side,
        test_inputs=session.test_inputs if check.name == "test" else None,
    )


def command_checking(
    check: CommandCheck,
    *,
    session: Session,
    language: str,
) -> Checking:
    return Checking(
        check=command_check_name(language, check=check),
        units=units_of(check),
        execution=session.host.profile,
        arguments=FrozenList(argv(check, pins=session.run.pins)),
        checkers=FrozenList(),
        version=version_of(
            pinned(check.tools, session=session, toolchain=Toolchain.SYSTEM),
            outside=None,
        ),
    )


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


def checkings_of(session: Session, *, project: Project) -> Iterator[Checking]:
    language = project.language
    yield from (
        checking_of(check, session=session, language=language)
        for check in session.declared.checks
        if not isinstance(check.run, Verdict)
        and (session.run.selection.mode == "mutate" or check.name != MUTATION)
    )


def chosen_checkings(
    session: Session,
    *,
    project: Project,
    every: Iterable[Checking],
) -> FrozenList[Checking]:
    language = project.language
    selection = session.run.selection
    chosen = FrozenOrderedSet(
        check_name(language, check=check.name)
        for check in chosen_checks(selection, checks=session.declared.checks)
    )
    return FrozenList((
        *(each for each in every if each.check in chosen),
        *(
            command_checking(check, session=session, language=language)
            for check in chosen_command_checks(
                selection,
                command_checks=project.command_checks.entries,
            )
        ),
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


@catching(OverBudgetError)
def bounded_attempt(attempt: Callable[[], Ran], *, budget: float) -> Ran:
    with bounded(budget):
        return attempt()


def budgeted(
    session: Session,
    *,
    budget: float,
    log: Path,
    attempt: Callable[[], Ran],
    timing: Timing = Timing.NORMAL,
) -> Ran:
    started = session.host.clock()
    if budget <= 0:
        told = f"{UNMEASURED}: mutation run budget exhausted"
        return over(log, seconds=0, told=told, timing=Timing.NORMAL)
    opening = measurements.opening_check()
    match found := bounded_attempt(attempt, budget=budget):
        case Err():
            if opening is not None:
                measurements.ended_check(opening, ending="timeout")
            seconds = session.host.clock() - started
            told = over_budget(
                round(seconds), budget=ceil(budget), log=str(log)
            )
            return over(log, seconds=seconds, told=told, timing=timing)
        case Ok(value=ran):
            if opening is not None and ran.logged is not None:
                measurements.ended_check(opening)
            return ran
        case _:
            assert_never(found)


def over(log: Path, *, seconds: float, told: str, timing: Timing) -> Ran:
    logged = Logged(log=str(log), seconds=seconds)
    if timing is Timing.REPORT:
        noted(log, line=f"{UNMEASURED}: {told}")
        return FinishedRun(verdict=Verdict(status=Passed()), logged=logged)
    noted(log, line=told)
    return TimedOutRun(
        verdict=Verdict(status=Failed(reason=Reason(text=told))),
        logged=logged,
    )


def noted(log: Path, *, line: str) -> None:
    append = f"{line}\n" >> std.files.write(str, mode="append") >> log
    raised(runtime.run(append, core_limit=1))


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
    if reached.manifest is not None and any(
        before.keys.session.files.get(path)
        != fresh.keys.session.files.get(path)
        for path in (
            within(before.part, path=CHECKS_TOML),
            within(before.part, path=reached.manifest),
        )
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
        case PerCase() | PerTest() if (
            before.keys.session.files != fresh.keys.session.files
        ):
            return state
        case _:
            return None


def remembered(
    session: Session,
    *,
    state: State,
    reached: Reached,
    ran: Ran,
) -> State:
    library, repository_at_run = state.library, session.repo
    ran_units = FrozenList(
        scoped.keyed for scoped in reached.scopes if scoped.keyed is not None
    )
    match library, repository_at_run:
        case Opened(), Ok() if ran_units:
            pass
        case _:
            return state
    if message := changed_inputs(
        session.run, expected=reached.checking.test_inputs
    ):
        _ = session.host.tell(f"{message}\n")
        return replace(state, errors=state.errors + FrozenList((message,)))
    if (
        reached.manifest is None
        and reached.shipped_version is None
        and not any(each.keys for each in ran_units)
    ):
        return state
    started = session.host.clock()
    fresh = refreshed(library)
    indexing = indexed(session, before=state.indexing, started=started)
    match fresh:
        case Opened():
            pass
        case failed:
            return replace(
                state,
                errors=state.errors
                + FrozenList((unopened(session.run.project, failed=failed),)),
                indexing=indexing,
            )
    refreshed_state = replace(state, library=fresh, indexing=indexing)
    if changed := changed_test_state(
        refreshed_state, reached=reached, before=library, fresh=fresh
    ):
        return changed
    return retained(session, state=refreshed_state, reached=reached, ran=ran)


def retained(
    session: Session,
    *,
    state: State,
    reached: Reached,
    ran: Ran,
) -> State:
    match state.library, session.repo:
        case Opened() as fresh, Ok(repo):
            pass
        case _:
            return state
    after = current_keys(
        session, project=state.project, library=fresh, checking=reached.checking
    )
    if after.unknown:
        return replanned(state, checking=reached.checking, batch=after)
    commit = resolved(top(repo), revision="HEAD") or ""
    if reached.audit is not None:
        _ = reached.audit.finish(fresh, commit=commit)
    planned = after.keyed.get(reached.checking.check, FrozenList())
    execution = observing(reached, verdict=ran.verdict, after=planned)
    kept = observe(
        observed(execution, keys=fresh.keys, part=fresh.part),
        keys=fresh.keys,
        commit=commit,
        local=(
            Outcomes(repository=repo, local=queue_evidence.LOCAL)
            if session.run.selection.mode == "queue"
            else None
        ),
    )
    return replace(state, written=FrozenList((*state.written, *kept)))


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


def overruns(
    session: Session,
    *,
    reached: Reached,
    ran: Ran,
) -> OrderedMapping[ScopeName, Reason]:
    if ran.logged is None:
        return FrozenOrderedDict()
    limit = unit_limit(
        reached.name, kind=reached.kind, budgets=session.run.pins.budgets
    )
    count = len(reached.scopes)
    elapsed = (
        None
        if isinstance(reached.checking.units.grain, PerTest)
        else ran.logged.seconds
    )
    return FrozenOrderedDict(
        (scoped.scope, problem)
        for scoped in reached.scopes
        if scoped.scope not in ran.verdict.unrun
        if (
            problem := overrun(
                reached.name,
                scope=scoped.scope,
                elapsed=measured_seconds(
                    scoped.scope,
                    reported=ran.verdict.duration_by_scope,
                    elapsed=elapsed,
                    units=count,
                ),
                limit=limit,
                log=ran.logged.log,
            )
        )
        is not None
    )


def limited(
    checked: CheckResult,
    *,
    exceeded: OrderedMapping[ScopeName, Reason],
) -> CheckResult:
    match checked.decision, exceeded.get(checked.scope):
        case LoggedRun(
            status=Passed() | Flaky(), logged=logged
        ), Reason() as reason:
            return replace(
                checked,
                decision=LoggedRun(status=Failed(reason=reason), logged=logged),
            )
        case _:
            return checked


def concluded(
    session: Session,
    *,
    state: State,
    reached: Reached,
    ran: Ran,
) -> State:
    charged = charged_of(state, reached=reached, ran=ran)
    exceeded = overruns(session, reached=reached, ran=charged)
    results = FrozenList(
        limited(
            result(session, reached=reached, ran=charged, scoped=scoped),
            exceeded=exceeded,
        )
        for scoped in reached.scopes
    )
    measurements.checked(
        session.run,
        check=reached.name,
        scopes=reached.scopes,
        verdict=replace(charged.verdict, status=Failed())
        if exceeded
        else charged.verdict,
    )
    told = reported(
        session,
        state=timed(session, state=state, name=reached.name, ran=charged),
        results=results,
    )
    if counts := charged.verdict.survivors:
        measurements.write(session.run, repo=session.repo, survivors=counts)
    eligible = (
        replace(
            reached,
            audit=None,
            scopes=FrozenList(
                scoped
                for scoped in reached.scopes
                if scoped.scope not in exceeded
            ),
        )
        if exceeded
        else reached
    )
    completed_scopes = FrozenOrderedSet(
        (reached.checking.check, result.scope)
        for result in results
        if isinstance(result.decision, LoggedRun)
        and isinstance(result.decision.status, Passed | Flaky)
    )
    executed_state = replace(told, completed=told.completed | completed_scopes)
    return remembered(
        session, state=executed_state, reached=eligible, ran=charged
    )


def observing(
    reached: Reached,
    *,
    verdict: Verdict,
    after: OrderedSequence[Keyed],
) -> Observing:
    return Observing(
        grain=reached.checking.units.grain,
        verdict=verdict,
        ran=FrozenList(stale_in(reached.scopes)),
        after=FrozenList(after),
    )


def charged_of(state: State, *, reached: Reached, ran: Ran) -> Ran:
    match state.library:
        case Opened(keys=keys, part=part):
            execution = observing(
                reached, verdict=ran.verdict, after=FrozenList()
            )
            return replace(
                ran, verdict=attributed(execution, keys=keys, part=part)
            )
        case _:
            return ran


def planned_units(state: State, *, check: str) -> FrozenList[Keyed]:
    return state.units.get(check, FrozenList())


def standings_of(state: State, *, check: str) -> Iterator[Standing] | None:
    library = state.library
    if library is None:
        return None
    found = standings(planned_units(state, check=check), keys=library.keys)
    return (
        replace(
            each,
            findings=FrozenList(
                recalled(finding, part=library.part)
                for finding in each.failed.findings
            ),
        )
        if each.failed is not None
        else each
        for each in found
    )


def stale_in(scopes: Iterable[Scoped]) -> Iterator[Keyed]:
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


def replanned(state: State, *, checking: Checking, batch: Batch) -> State:
    return replace(
        state,
        units=state.units
        | FrozenOrderedDict((
            (checking.check, batch.keyed.get(checking.check, FrozenList())),
        )),
        errors=state.errors + batch.unknown,
    )


def current_keys(
    session: Session,
    *,
    project: Project,
    library: Opened,
    checking: Checking,
) -> Batch:
    checkings = checkings_of(session, project=project)
    growing = growing_of(session, library=library, checkings=checkings)
    return keyed((checking,), growing=growing)


def rekeyed(session: Session, *, state: State, checking: Checking) -> State:
    match checking.units.grain, state.library:
        case PerMutant(), Opened() as library:
            batch = current_keys(
                session,
                project=state.project,
                library=library,
                checking=checking,
            )
            return replanned(state, checking=checking, batch=batch)
        case _:
            return state


def check_standings(state: State, *, check: Check) -> Iterator[Standing] | None:
    name = check_name(state.project.language, check=check.name)
    if state.library is not None:
        match check.run:
            case PerDefinition() as run if (
                run.mutation_selection is MutationPrecision.EXACT
            ):
                return (
                    Standing(keyed=each, outcome=None)
                    for each in state.units.get(name, FrozenList())
                )
            case _:
                pass
    return standings_of(state, check=name)


def checked(state: State, check: Check, *, session: Session) -> State:
    if session.run.selection.mode == "queue" and state.errors:
        return state
    project = state.project
    checking = checking_of(check, session=session, language=project.language)
    current = rekeyed(session, state=state, checking=checking)
    if current.errors != state.errors:
        return current
    planned = planned_check(
        session.run.selection,
        project=project,
        standings=check_standings(current, check=check),
        check=check,
    )
    told = reported(session, state=current, results=planned.results)
    scopes = FrozenList(running(planned.scopes))
    if not scopes:
        return told
    slots = pool.slots(session.run.environment)
    claim = (
        pool.granted(slots, owned=1)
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


def split_needed(
    ran: Ran,
    *,
    check: Check,
    limit: int,
    remaining: float,
    budget: int,
) -> bool:
    match ran, check.run:
        case TimedOutRun(), _:
            return remaining > budget
        case (
            FinishedRun(
                logged=Logged(seconds=seconds), verdict=Verdict(status=Passed())
            ),
            PerDefinition(mutation_selection=MutationPrecision.SCOPED),
        ):
            return seconds > limit and not ran.verdict.duration_by_scope
        case _:
            return False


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
    audit = (
        pytest_audit.pending(
            state.library,
            scopes=scopes,
            planned=planned_units(state, check=batching.checking.check),
            directory=session.run.logs,
            run=state.project.context.tools.run,
        )
        if session.run.selection.mode == "run"
        else None
    )
    context = replace(
        state.project.context,
        jobs=batching.jobs,
        test_environment=declared_test_environment(session.run)
        if batching.check.name in {"test", MUTATION}
        else FrozenOrderedDict(),
    )
    return Attempt(
        context=context,
        audit=audit,
        open_tree=state.library.keys.tree_run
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
        timing=check.options.timing
        if check.name != MUTATION
        else Timing.NORMAL,
        log=log_of(attempt.context, name=check.name),
        attempt=partial(
            executed,
            session.host,
            attempt=attempt,
            check=check,
            chosen=chosen,
        ),
    )
    if (
        deadline is not None
        and len(scopes) > 1
        and split_needed(
            ran,
            check=check,
            limit=session.run.pins.budgets.mutation,
            remaining=remaining,
            budget=budget,
        )
    ):
        measurements.checked(
            session.run,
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
    reached = Reached(
        name=check.name,
        checking=batching.checking,
        scopes=FrozenList(scopes),
        kind="check",
        shipped_version=shipment,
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
    check: CommandCheck,
    *,
    session: Session,
) -> State:
    if state.errors and (
        check.manifest is not None or session.run.selection.mode == "queue"
    ):
        return state
    project = state.project
    checking = command_checking(
        check,
        session=session,
        language=project.language,
    )
    planned = planned_command_check(
        session.run.selection,
        project=project,
        standings=standings_of(state, check=checking.check),
        check=check,
    )
    told = reported(session, state=state, results=planned.results)
    scopes = FrozenList(running(planned.scopes))
    if not scopes:
        return told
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
        status_of=state_status,
    )


def state_status(state: State) -> RunStatus:
    return run_status(state.statuses, errors=state.errors)


def executed_checks(session: Session, *, state: State) -> State:
    checks = chosen_checks(
        session.run.selection,
        checks=session.declared.checks,
    )
    after_checks = reduce(partial(checked, session=session), checks, state)
    command_checks = after_checks.project.command_checks.entries
    return reduce(
        partial(command_checked, session=session),
        chosen_command_checks(
            session.run.selection,
            command_checks=command_checks,
        ),
        after_checks,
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


def executions(state: State) -> Iterator[str]:
    if state.library is not None:
        yield from receipts.needed(
            str(state.library.part.path),
            units=state.units,
            completed=state.completed,
        )


def finished(session: Session, *, state: State) -> int:
    status = state_status(state)
    if (
        status == "passed"
        and session.run.selection.mode in {"run", "queue"}
        and session.host.journal is not None
    ):
        receipts.recorded(
            session.host.journal,
            project=session.run.project,
            stage=session.run.selection.stage,
            executions=executions(state),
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


def verification_standings(
    state: State,
    *,
    check: str,
    accepted: OrderedSet[str],
) -> Iterator[Standing]:
    found = standings_of(state, check=check)
    if state.library is None:
        return
    if found is None:
        return
    scopes = state.units.get(check, FrozenList())
    stamps = receipts.needed(
        str(state.library.part.path),
        units=FrozenOrderedDict(((check, scopes),)),
    )
    confirmed = any(stamp in accepted for stamp in stamps)
    yield from (
        replace(each, outcome=outcomes.Passed())
        if confirmed and not each.keyed.keys
        else each
        for each in found
    )


def surveyed(session: Session, *, state: State) -> Plan:
    if state.errors:
        return Plan(errors=state.errors)
    return plan(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
        standings=FrozenOrderedDict(
            (
                check,
                verification_standings(
                    state, check=check, accepted=session.host.accepted
                ),
            )
            for check in state.units
        )
        if state.library is not None
        else None,
    )


def verified(session: Session, *, state: State) -> int:
    planned = surveyed(session, state=state)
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
    repo: Result[Repository, GitFailure],
) -> Opened | NoLibrarian | str:
    project = started.project
    match repo:
        case Ok(found):
            match opened(
                project,
                root=top(found),
                environment=started.environment,
            ):
                case Opened() | NoLibrarian() as library:
                    return library
                case failed:
                    return unopened(started.project, failed=failed)
        case _:
            return NoLibrarian(project=project)


def initial(
    session: Session,
    *,
    project: Project,
    errors: OrderedSequence[str],
) -> State:
    started = session.run
    mode = started.selection.mode
    lasted = durations.remembered(session.durations)
    unkeyed = FrozenOrderedDict[str, FrozenList[Keyed]]()
    opening = session.host.clock()
    found = library_of(started, repo=session.repo)
    indexing = indexed(session, before=Indexing(), started=opening)
    match found:
        case Opened() as opened_library:
            profile = session.host.profile
            library = (
                replace(opened_library, enforced=FrozenOrderedSet((profile,)))
                if profile is not None
                else opened_library
            )
            every = FrozenList(checkings_of(session, project=project))
            batch: Batch = keyed(
                chosen_checkings(session, project=project, every=every),
                growing=growing_of(session, library=library, checkings=every),
            )
            return State(
                project=project,
                library=library,
                units=batch.keyed,
                errors=FrozenList((*errors, *batch.unknown)),
                lasted=lasted,
                indexing=indexing,
            )
        case NoLibrarian() if mode not in {"verify", "queue"}:
            _ = session.host.tell(unkept(started.project))
            return State(
                project=project,
                library=None,
                units=unkeyed,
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
        units=unkeyed,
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
        installed_standards=installed_identity(
            top(repo.value), language=started.package.language
        )
        if isinstance(repo, Ok) and started.home == packaged_pins()
        else None,
    )
    return Prepared(
        session=session,
        project=project_of(started, context=context),
        input_error=inputs.error if isinstance(inputs, Err) else None,
    )


def aggregate_mutations(
    session: Session,
    *,
    project: Project,
    library: Opened,
) -> Batch:
    selection = replace(session.run.selection, mode="mutate")
    relevant = chosen_checks(selection, checks=session.declared.checks)
    if not relevant:
        return Batch(keyed=FrozenOrderedDict(), unknown=FrozenList())
    mutation = replace(
        session, run=replace(session.run, selection=selection), test_inputs=None
    )
    every = FrozenList(checkings_of(mutation, project=project))
    return keyed(
        chosen_checkings(mutation, project=project, every=every),
        growing=growing_of(mutation, library=library, checkings=every),
    )


@final
@record
class PlanKeys:
    verification: FrozenOrderedSet[str]
    mutations: FrozenOrderedSet[str]
    executions: FrozenOrderedSet[str]


def addresses[S: OrderedSequence[Keyed]](
    groups: OrderedMapping[str, S],
) -> Iterator[str]:
    units = chain.from_iterable(groups.values())
    return (key for unit in units for key in unit.keys.values())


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
    if state.library is None:
        return Err(FrozenList((unverifiable(started.project),)))
    mutations = aggregate_mutations(
        session, project=project, library=state.library
    )
    if mutations.unknown:
        return Err(mutations.unknown)
    executions = receipts.needed(
        str(state.library.part.path), units=state.units
    )
    plan = PlanKeys(
        verification=FrozenOrderedSet(addresses(state.units)),
        executions=FrozenOrderedSet(executions),
        mutations=FrozenOrderedSet(addresses(mutations.keyed)),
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
                units=FrozenOrderedDict(),
                errors=errors + FrozenList((found.input_error,)),
            ),
        )
    state = initial(session, project=project, errors=errors)
    if started.selection.mode != "verify":
        return finished(session, state=carried(session, state=state))
    return verified(session, state=state)
