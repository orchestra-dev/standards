from contextlib import nullcontext
from enum import Enum, auto
from functools import partial, reduce
from itertools import chain
from os import pathsep
from pathlib import Path, PurePosixPath
from time import time_ns
from typing import Final, Never, Protocol, assert_never
lazy from collections.abc import (
    Callable,
    Iterable,
    Iterator,
)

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
    FixedInput,
    InputEffect,
    RunnerProfile,
    VersionedInput,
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
from librarian.shell.execution import Output, Workers
from librarian.shell.interfaces.verification import Checks, Driver, Reply
from librarian.shell.results import private_outcomes
from std import runtime
from std.codec import Json, decode, encode
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedCollection,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import duplicated
from std.effect import (
    Effect,
    Scope,
    Steps,
    do,
    settled,
)
from std.record import amend, field, record, stateful, to
from std.result import Err, Ok, Result, raised, value
from std.stream import streamed
lazy from librarian.core.hermetic import TreeRun, Unrunnable
lazy from librarian.core.keys import KeyingRefused
lazy from librarian.core.tree import RepoPath
lazy from librarian.shell.execution import Task
lazy from librarian.shell.interfaces.library import Keys
lazy from librarian.shell.pytest_audit import PytestRun
lazy from std.schema import Malformed

from checks.base.values import (
    Failed,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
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
    Finished,
    JobAllocation,
    Launch,
    Launches,
    PerDefinition,
    ProgramLookup,
    Toolchain,
    Tools,
    Whole,
    Workspace,
    program_path,
    unlocated,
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
    Declaration,
    Evidence,
    Plan,
    Planned,
    Scoped,
    Selection,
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
from checks.plan.verdicts import NOT_STARTED, explained
from checks.runtime import (
    measurements,
    notes,
    process,
    pytest_audit,
    queue_evidence,
    receipts,
)
from checks.runtime.adapters import completed
from checks.runtime.cache import workers
from checks.runtime.eligibility import Eligibility, eligibility
from checks.runtime.git import (
    listed,
    repository,
    resolved,
    top,
    tracks_modes,
)
from checks.runtime.installed_tools import packaged_pins
from checks.runtime.keying import (
    Input,
    InputMissing,
    context_of,
    declared,
    input_digest,
    project_of,
    test_inputs_of,
)
from checks.runtime.measurements import Spent
from checks.runtime.mutation import plan_mutations
from checks.runtime.standards_source import installed_identity
from checks.runtime.stream import emit
from checks.runtime.temp import scratch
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
    repo_path,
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
    CheckWork,
    Context,
    Definition,
    Invocation,
    WholeStep,
)
lazy from checks.plan.host import Clock, NoteFailure, RunRoot, Write
lazy from checks.plan.package import Run
lazy from checks.plan.results import Status
lazy from checks.plan.selection import Mode, Project
lazy from checks.plan.units import Wanted
lazy from checks.runtime.git import Repository
lazy from checks.runtime.keying import Declared
lazy from checks.runtime.measurements import Services, Unmeasured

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


@stateful
class Host:
    interpreter: str | None
    clock: Clock
    write: Write
    tell: Write
    profile: RunnerProfile | None = None
    accepted: FrozenOrderedSet[str] = FrozenOrderedSet()
    journal: RunRoot | None = None


@stateful
class Session:
    run: Run
    host: Host
    declared: Declared
    repo: Result[Repository, GitFailure]
    test_inputs: str | None = None
    installed_standards: str | None = None


@stateful
class Remote:
    folder: Path
    mode: Mode
    environment: FrozenOrderedDict[str, str]
    tools: Tools
    tell: Write


@record
class FinishedRun:
    verdict: Verdict
    logged: Logged | None = None


@record
class Early:
    ran: FinishedRun
    interval: measurements.Interval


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
    indexing: Indexing = field(default_factory=Indexing)
    spent: measurements.Spent = measurements.Spent()
    early: FrozenOrderedDict[str, Early] = FrozenOrderedDict()

    @property
    def plan(self) -> verification.Plan | None:
        return self.program.plan if self.program is not None else None


@stateful
class Reached:
    name: str
    checking: Checking
    scopes: FrozenList[Scoped]
    kind: Kind
    shipped_version: str | None = None
    manifest: PurePosixPath | None = None
    audit: pytest_audit.Pending | None = None


@stateful
class Batching:
    check: Check
    checking: Checking
    jobs: int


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
    chosen = FrozenList.of(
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
    return FrozenOrderedDict(*chosen, *chain, *modes)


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
                FrozenList.of(
                    Input("environment", name, value)
                    for name, value in sorted(env.items())
                )
            )
            tokens = FrozenList.of(
                token
                for argument in arguments
                for token in argument_identity(
                    argument, root=root, shipped=check.shipped
                )
            )
            return FrozenList(
                *tokens, "cwd", directory, "environment", environment
            )
        case _ if check.units.tool == "pytest":
            return FrozenList("python", "-m", "pytest", *pytest_audit.ARGUMENTS)
        case _:
            return FrozenList()


SCRUBBED: Final = FrozenOrderedSet(
    "PATH", "HOME", "CARGO_HOME", "RUSTUP_HOME", "TMPDIR"
)

CARRIED: Final = SCRUBBED | FrozenOrderedSet(
    "LANG",
    "LC_ALL",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "UV_CACHE_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
)


def derived_recipe(session: Session, *, root: Path) -> RepoPath | None:
    match session.repo:
        case Ok(value=repo):
            known = CHECKS_TOML in listed(repo)
            return repo_path(root / CHECKS_TOML, root=root) if known else None
        case _:
            return None


ENVIRONMENT_FILES: Final = FrozenOrderedSet("uv.lock", ".python-version")


def environment_inputs(
    check: Check,
    *,
    session: Session,
    root: Path,
) -> FixedInput | VersionedInput:
    settings = session.run.project.relative_to(root) / "pyproject.toml"
    wanted = FrozenOrderedSet.of(
        PurePosixPath(name) for name in (*ENVIRONMENT_FILES, settings)
    )
    match check.options.workspace, session.repo:
        case Workspace.TRACKED_TREE, Ok(value=repo):
            tracked = wanted & listed(repo)
        case _:
            tracked = FrozenOrderedSet[PurePosixPath]()
    if not tracked:
        return FixedInput()
    return VersionedInput(
        files=FrozenOrderedSet.of(
            found
            for path in tracked
            if (found := repo_path(root / path, root=root)) is not None
        )
    )


def declared_profile(check: Check, *, session: Session) -> RunnerProfile | None:
    project: Path = session.run.project
    match check.recipe, check.launches, repository_root(session):
        case str() as recipe, _, Path() as root:
            found = repo_path(project / recipe, root=root)
        case None, Launches.NONE | Launches.PINNED, Path() as root:
            found = derived_recipe(session, root=root)
        case _:
            found = None
    match found, repository_root(session):
        case RepoPath() as recipe, Path() as root:
            installed = environment_inputs(check, session=session, root=root)
        case _:
            return None
    fixed = FrozenOrderedDict.of_pairs(
        (effect, FixedInput()) for effect in InputEffect
    )
    return RunnerProfile(
        recipe=recipe,
        inputs=fixed
        | FrozenOrderedDict((InputEffect.NATIVE_INPUTS, installed)),
    )


def declared_profiles(session: Session) -> Iterator[RunnerProfile]:
    yield from (
        profile
        for check in session.declared.checks
        if (profile := declared_profile(check, session=session)) is not None
    )


def scrubbed(
    environment: OrderedMapping[str, str],
) -> Iterator[tuple[str, str]]:
    yield from (
        (name, value) for name, value in environment.items() if name in SCRUBBED
    )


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
    versions = FrozenOrderedDict(*tools.items(), *policy)
    return Checking(
        check=check_name(language, check=check.name),
        units=check.units,
        execution=session.host.profile
        or declared_profile(check, session=session),
        arguments=arguments_of(check, root=root),
        checkers=check.checkers,
        version=version_of(versions, outside=revision),
        shipped=(
            Shipped(
                paths=FrozenList.of(Path(path) for path in check.shipped),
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
        arguments=FrozenList.of(argv(check, pins=session.run.pins)),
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
    named = FrozenOrderedDict.of_pairs(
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
    chosen = FrozenOrderedSet.of(
        check_name(language, check=check.name)
        for check in chosen_checks(selection, checks=session.declared.checks)
    )
    return FrozenList(
        *(each for each in every if each.check in chosen),
        *(
            command_checking(check, session=session, language=language)
            for check in chosen_command_checks(
                selection,
                command_checks=project.command_checks.entries,
            )
        ),
    )


def log_of(context: Context, *, name: str) -> Path:
    return context.logs / f"{name}.log"


def shown(data: bytes) -> str:
    return data.decode(errors="replace")


def logged(log: Path) -> Effect[str, OSError]:
    return log >> std.files.read >> shown


def missing_of(context: Context, *, command: Command) -> str | None:
    program, *_ = command.argv
    found = context.tools.locate(
        ProgramLookup(program=program_path(command), environment=command.env),
    )
    return None if found else program


@do
def commanded(
    *,
    context: Context,
    check: CommandCheck | Check,
    command: Command,
) -> Steps[FinishedRun, OSError]:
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
    status = yield from process.logged(context.tools, command=command, log=log)
    text = yield from logged(log)
    return FinishedRun(
        verdict=command_verdict(check, status=status, log=text),
        logged=Logged(log=str(log)),
    )


type OnTree = Callable[
    [TreeRun | Unrunnable], Effect[Verdict, OSError | Malformed, Scope]
]


class LendTree(Protocol):
    @staticmethod
    def __call__(
        work: OnTree,
        /,
    ) -> Effect[Verdict, OSError | Malformed, Scope]: ...


def unprepared(error: OSError | Malformed) -> Verdict:
    return Verdict(status=Failed(reason=Reason(text=str(error))))


@stateful
class Attempt:
    context: Context
    lend_tree: LendTree | None = None
    audit: pytest_audit.Pending | None = None

    @do
    def _context(
        self,
        tree: TreeRun | Unrunnable | None,
    ) -> Steps[Context, OSError | Malformed]:
        match tree:
            case EnvironmentFailed():
                return amend(self.context, to(Context, test_tree=tree))
            case None:
                root = self.context.project
            case _:
                root = Path(tree.root)
        launch = (
            (yield from self.audit.prepared(root))
            if self.audit is not None
            else None
        )
        return amend(
            self.context,
            to(Context, test_tree=tree, audit_pytest=launch),
        )

    @do
    def _checked(
        self,
        tree: TreeRun | Unrunnable | None,
        *,
        run: WholeStep,
    ) -> Steps[Verdict, OSError | Malformed, Scope]:
        context = yield from self._context(tree)
        verdict = yield from run(context)
        return verdict

    def perform(self, run: WholeStep, /) -> CheckWork:
        checking = partial(self._checked, run=run)
        work = (
            self.lend_tree(checking)
            if self.lend_tree is not None
            else checking(None)
        )
        return work | unprepared


@do
def refused_launch(
    invocation: Invocation,
    /,
    *,
    marker: Path,
) -> Steps[Finished, Never, Never]:
    asked = " ".join(invocation.argv)
    _ = yield from (asked >> std.files.File(marker)).merged()
    return Finished(status=NOT_STARTED, stderr=asked.encode())


def launch_marker(context: Context, *, name: str) -> Path:
    return context.logs / f"{name}.launched"


def sealed(attempt: Attempt, *, check: Check) -> Attempt:
    if check.launches is not Launches.NONE:
        return attempt
    marker = launch_marker(attempt.context, name=check.name)
    tools = Tools(
        run=partial(refused_launch, marker=marker),
        locate=unlocated,
    )
    return amend(
        attempt,
        to(Attempt, context=amend(attempt.context, to(Context, tools=tools))),
    )


def narrowed(
    invocation: Invocation,
    /,
    *,
    run: Launch,
    ambient: OrderedMapping[str, str],
) -> Effect[Finished]:
    own = FrozenOrderedDict.of_pairs(
        (name, value)
        for name, value in invocation.env.items()
        if name in CARRIED or ambient.get(name) != value
    )
    return run(amend(invocation, to(Invocation, env=own)))


def fixed(attempt: Attempt, *, check: Check) -> Attempt:
    if check.launches is not Launches.PINNED:
        return attempt
    context = attempt.context
    launch = partial(
        narrowed,
        run=context.tools.run,
        ambient=context.environment,
    )
    tools = amend(context.tools, to(Tools, run=launch))
    return amend(
        attempt, to(Attempt, context=amend(context, to(Context, tools=tools)))
    )


@do
def launch_checked(
    ran: FinishedRun,
    *,
    context: Context,
    check: Check,
) -> Steps[FinishedRun, OSError]:
    marker = launch_marker(context, name=check.name)
    asked = yield from (marker >> std.files.optional(std.files.read >> shown))
    if check.launches is not Launches.NONE or asked is None:
        return ran
    text = (
        f"{check.name} is declared to launch nothing, but it asked for"
        f" `{asked}`"
    )
    failed = Verdict(status=Failed(reason=Reason(text=text)))
    return amend(ran, to(FinishedRun, verdict=failed))


@do
def stepped(
    *,
    attempt: Attempt,
    name: str,
    run: WholeStep,
) -> Steps[FinishedRun, OSError, Scope]:
    log: Path = log_of(attempt.context, name=name)
    _ = yield from (b"" >> std.files.Log(log))
    verdict = yield from attempt.perform(run)
    match verdict.status:
        case Skipped():
            return FinishedRun(verdict=verdict)
        case Passed() | Failed() | Flaky():
            text = yield from logged(log)
            return FinishedRun(
                verdict=explained(verdict, log=text),
                logged=Logged(log=str(log)),
            )
        case _:
            assert_never(verdict.status)


@stateful
class Chosen:
    selected: OrderedSet[str]
    definitions: FrozenList[Definition] = field(default_factory=FrozenList)
    plan_mutations: PlanMutations | None = None
    scopes: FrozenOrderedDict[str, ScopeName] = field(
        default_factory=FrozenOrderedDict,
    )


def executed(
    *,
    attempt: Attempt,
    check: Check,
    chosen: Chosen,
) -> Effect[FinishedRun, OSError, Scope]:
    context = attempt.context
    match check.launches, check.run:
        case (Launches.ANY | Launches.PINNED, _) | (_, Command() | Verdict()):
            pass
        case _:
            running = executed(
                attempt=sealed(attempt, check=check),
                check=amend(check, to(Check, launches=Launches.ANY)),
                chosen=chosen,
            )
            return running >> partial(
                launch_checked, context=context, check=check
            )
    match check.run:
        case Command() as command:
            placed = amend(
                command,
                to(
                    Command,
                    env=(
                        FrozenOrderedDict.of_pairs(
                            scrubbed(context.environment)
                        )
                        if check.recipe is not None
                        else context.environment
                    )
                    | command.env,
                    cwd=(context.project / command.cwd).as_posix(),
                ),
            )
            return commanded(
                context=context,
                check=check,
                command=placed,
            )
        case Verdict() as verdict:
            return settled(Ok(FinishedRun(verdict=verdict)))
        case Whole(run=run):
            return stepped(
                attempt=fixed(attempt, check=check),
                name=check.name,
                run=run,
            ) >> partial(run_scoped, scopes=chosen.scopes)
        case PerDefinition(run=run):
            mutation = amend(
                context, to(Context, plan_mutations=chosen.plan_mutations)
            )
            return stepped(
                attempt=amend(attempt, to(Attempt, context=mutation)),
                name=check.name,
                run=partial(run, definitions=chosen.definitions),
            )
        case step:
            selected = FrozenList.of(chosen.selected)
            return stepped(
                attempt=attempt,
                name=check.name,
                run=partial(step, selected=selected),
            ) >> partial(run_scoped, scopes=chosen.scopes)


def run_scoped(
    ran: FinishedRun,
    *,
    scopes: OrderedMapping[str, ScopeName],
) -> FinishedRun:
    verdict = unrun_scoped(ran.verdict, scopes=scopes)
    return amend(ran, to(FinishedRun, verdict=verdict))


def unrun_scoped(
    verdict: Verdict,
    *,
    scopes: OrderedMapping[str, ScopeName],
) -> Verdict:
    return amend(
        verdict,
        to(
            Verdict,
            duration_by_scope=FrozenOrderedDict.of_pairs(
                (scopes.get(test, test), seconds)
                for test, seconds in verdict.duration_by_scope.items()
            ),
            unrun=FrozenOrderedDict.of_pairs(
                (scopes.get(test, test), reason)
                for test, reason in verdict.unrun.items()
            ),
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
        argv=FrozenList.of(argv(check, pins=context.pins)),
        env=env,
        cwd=context.project.as_posix(),
    )


@do
def measured(
    work: Effect[FinishedRun, OSError, Scope],
) -> Steps[FinishedRun, OSError, Scope]:
    opening = measurements.opening_check()
    ran = yield from work
    if opening is not None and ran.logged is not None:
        measurements.ended_check(opening)
    return ran


def result(
    session: Session,
    *,
    reached: Reached,
    ran: FinishedRun,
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
        findings=FrozenList.of(verdict.findings),
    )


@do
def changed_inputs(
    run: Run,
    *,
    expected: str | None,
) -> Steps[str | None, Never]:
    if expected is None:
        return None
    match (yield from test_inputs_of(run).merged()):
        case InputMissing(message=error):
            return error
        case actual if actual != expected:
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
        return amend(
            state, to(State, errors=state.errors + FrozenList(message))
        )
    shipment = reached.shipped_version
    if shipment is not None and shipment != shipped_version(
        reached.checking, keys=fresh.keys
    ):
        message = "shipped test inputs changed during the run; fix: restore them and rerun"
        return amend(
            state, to(State, errors=state.errors + FrozenList(message))
        )
    match reached.checking.units.grain:
        case PerCase() | PerTest() if before.keys.codebase.changed(
            fresh.keys.codebase
        ):
            return state
        case _:
            return None


@do
def rechecked(
    state: State,
    keys: Keys,
    /,
    *,
    session: Session,
) -> Steps[execution.Rechecked[State], Never, Scope]:
    commit = Commit(resolved(session.run.project, revision="HEAD") or "")
    match state.library, state.program:
        case Opened() as before, execution.Program() as program:
            pass
        case _:
            return execution.Rechecked(
                state=state, requests=None, commit=commit
            )
    fresh = amend(before, to(Opened, keys=keys))
    updated = amend(state, to(State, library=fresh))
    message = yield from changed_inputs(
        session.run, expected=session.test_inputs
    )
    if message:
        _ = session.host.tell(f"{message}\n")
        failed = amend(
            updated, to(State, errors=state.errors + FrozenList(message))
        )
        return execution.Rechecked(state=failed, requests=None, commit=commit)
    for reached in state.reached:
        if changed := changed_test_state(
            updated, reached=reached, before=before, fresh=fresh
        ):
            return execution.Rechecked(
                state=changed, requests=None, commit=commit
            )
    chosen = yield from inputs_of(
        session,
        project=state.project,
        library=fresh,
        declarations=program.checks,
    )
    return execution.Rechecked(
        state=amend(updated, to(State, errors=updated.errors + chosen.unknown)),
        requests=None if chosen.unknown else chosen.known,
        commit=commit,
    )


@do
def timed_recheck(
    state: State,
    keys: Keys,
    /,
    *,
    session: Session,
) -> Steps[execution.Rechecked[State], Never, Scope]:
    started = session.host.clock()
    found = yield from rechecked(state, keys, session=session)
    seconds = session.host.clock() - started
    spent = amend(
        found.state.spent,
        to(
            Spent,
            recheck_seconds=found.state.spent.recheck_seconds + seconds,
        ),
    )
    return amend(
        found,
        to(
            execution.Rechecked[State],
            state=amend(found.state, to(State, spent=spent)),
        ),
    )


def reported(
    session: Session,
    *,
    state: State,
    results: OrderedSequence[CheckResult],
) -> State:
    for told in results:
        emit(session.host.write, record=check_line(told))
    found: FrozenList[Status] = FrozenList.of(
        status_of(told.decision) for told in results
    )
    statuses = FrozenList(*state.statuses, *found)
    return amend(state, to(State, statuses=statuses))


@do
def concluded(
    session: Session,
    *,
    state: State,
    reached: Reached,
    ran: FinishedRun,
) -> Steps[State, Unmeasured, Services]:
    charged = charged_of(state, reached=reached, ran=ran)
    results = FrozenList.of(
        result(session, reached=reached, ran=charged, scoped=scoped)
        for scoped in reached.scopes
    )
    measurements.checked(
        kind=reached.kind,
        check=reached.name,
        scopes=reached.scopes,
        verdict=charged.verdict,
    )
    told = reported(session, state=state, results=results)
    if counts := charged.verdict.survivors:
        _ = yield from measurements.write(
            session.run, repo=session.repo, survivors=counts
        )
    if state.library is None:
        return told
    answers = observed(
        observing(reached, verdict=charged.verdict), part=state.library.part
    )
    completed = FrozenList.of(
        execution.Completion(
            scope=each.scope,
            outcome=answers.get(each.scope)
            if isinstance(each.decision, LoggedRun)
            and each.scope not in charged.verdict.unrun
            else None,
        )
        for each in results
    )
    return amend(
        told,
        to(
            State,
            completed=told.completed + completed,
            reached=told.reached + FrozenList(reached),
            audit=reached.audit.result() if reached.audit is not None else None,
        ),
    )


def observing(
    reached: Reached,
    *,
    verdict: Verdict,
) -> Observing:
    return Observing(
        grain=reached.checking.units.grain,
        verdict=verdict,
        ran=FrozenList.of(stale_in(reached.scopes)),
    )


def charged_of(
    state: State,
    *,
    reached: Reached,
    ran: FinishedRun,
) -> FinishedRun:
    match state.library:
        case Opened(keys=keys, part=part):
            attribution = observing(reached, verdict=ran.verdict)
            return amend(
                ran,
                to(
                    FinishedRun,
                    verdict=attributed(attribution, keys=keys, part=part),
                ),
            )
        case _:
            return ran


def stale_in(scopes: Iterable[Scoped]) -> Iterator[verification.Planned]:
    yield from (scoped.keyed for scoped in scopes if scoped.keyed is not None)


def scanned_together(
    plan: verification.Plan | None,
    *,
    pending: Iterable[verification.Planned],
) -> Iterator[verification.Planned]:
    stale = FrozenOrderedSet.of(pending)
    planned = plan.checks.values() if plan is not None else ()
    sharing = FrozenList.of(
        work for work in planned if not stale.isdisjoint(work)
    )
    yield from chain.from_iterable(sharing) if sharing else stale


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
                selected=FrozenOrderedSet.of(named),
                scopes=FrozenOrderedDict.of(named),
            )
        case PerRule(), Opened(part=part):
            every = scanned_together(state.plan, pending=stale_in(scopes))
            return Chosen(selected=file_ids(every, part=part))
        case PerCase() | PerTest() | PerRule(), _:
            return Chosen(selected=FrozenOrderedSet())
        case PerMutant(), Opened(part=part) as library:
            found = FrozenList.of(stale_in(scopes))
            return Chosen(
                selected=FrozenOrderedSet(),
                definitions=FrozenList.of(definitions_in(found, part=part)),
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
            return Chosen(selected=FrozenOrderedSet.of(state.project.members))


@do
def checked(
    state: State,
    *,
    planned: Planned[Check],
    session: Session,
) -> Steps[State, Unmeasured, Services]:
    if session.run.selection.mode == "queue" and state.errors:
        return state
    check = planned.declared
    checking = checking_of(
        check, session=session, language=state.project.language
    )
    told = reported(session, state=state, results=planned.results)
    scopes = planned.scopes
    if not scopes:
        return told
    claim = (
        workers(session.run.environment).expand()
        if check.options.jobs is JobAllocation.SHARED
        else nullcontext(1)
    )
    with claim as jobs:
        done = yield from batch_checked(
            told,
            scopes,
            session=session,
            batching=Batching(check=check, checking=checking, jobs=jobs),
        )
    return done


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
    pending = FrozenList.of(stale_in(scopes))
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
    context = amend(
        state.project.context,
        to(
            Context,
            jobs=batching.jobs,
            test_environment=declared_test_environment(session.run)
            if batching.check.name in {"test", MUTATION}
            else FrozenOrderedDict(),
        ),
    )
    return Attempt(
        context=context,
        audit=audit,
        lend_tree=state.library.keys.tree_run
        if state.library is not None
        and batching.check.options.workspace is Workspace.TRACKED_TREE
        else None,
    )


@do
def batch_checked(
    state: State,
    scopes: OrderedSequence[Scoped],
    *,
    session: Session,
    batching: Batching,
) -> Steps[State, Unmeasured, Services]:
    check = batching.check
    attempt = batch_context(
        state, scopes=scopes, session=session, batching=batching
    )
    chosen = chosen_of(check, state=state, scopes=scopes)
    shipment = test_shipment(batching.checking, library=state.library)
    name = declared_name(state.project.language, check=check)
    match state.early.get(name):
        case None:
            ran = yield from measured(
                executed(attempt=attempt, check=check, chosen=chosen)
            )
        case early:
            ran = early.ran
            measurements.timed_check(
                early.interval if ran.logged is not None else None
            )
    reached = Reached(
        name=check.name,
        checking=batching.checking,
        scopes=FrozenList.of(scopes),
        kind="check",
        shipped_version=shipment,
        audit=attempt.audit if not ran.verdict.unrun else None,
    )
    done = yield from concluded(session, state=state, reached=reached, ran=ran)
    return done


SHARED_WORK: Final = 2


def separable(check: Declaration) -> bool:
    match check:
        case Check(run=Verdict() | PerDefinition()):
            return False
        case Check():
            return (
                check.options.jobs is JobAllocation.SINGLE
                and check.options.workspace is not Workspace.TRACKED_TREE
                and not isinstance(
                    check.units.grain, PerCase | PerTest | PerMutant
                )
            )
        case _:
            return False


def started_early(
    _: object,
    _output: Output,
    /,
    *,
    selection: execution.Selection[Declaration],
    path: Path,
    state: State,
    session: Session,
) -> int:
    match selection.check:
        case Check() as check:
            pass
        case _:
            return 2
    scopes = FrozenList.of(Scoped(keyed=item) for item in selection.pending)
    checking = checking_of(
        check, session=session, language=state.project.language
    )
    attempt = batch_context(
        state,
        scopes=scopes,
        session=session,
        batching=Batching(check=check, checking=checking, jobs=1),
    )
    chosen = chosen_of(check, state=state, scopes=scopes)
    running = timed(executed(attempt=attempt, check=check, chosen=chosen))
    stored = running >> encode(Json(Early)) >> std.files.File(path)
    _ = raised(stored > runtime.run(core_limit=1))
    return 0


@do
def timed(
    work: Effect[FinishedRun, OSError, Scope],
) -> Steps[Early, OSError, Scope]:
    opened = time_ns()
    ran = yield from work
    interval = measurements.Interval(started_ns=opened, ended_ns=time_ns())
    return Early(ran=ran, interval=interval)


@do
def early_at(
    item: tuple[str, Path],
) -> Steps[tuple[str, Early], OSError | Malformed]:
    name, path = item
    early = yield from (path >> std.files.read >> decode(Json(Early)))
    return name, early


def side_by_side(
    state: State,
    *,
    pending: OrderedSequence[execution.Selection[Declaration]],
    session: Session,
) -> State:
    separate = FrozenList.of(each for each in pending if separable(each.check))
    if state.errors or len(separate) < SHARED_WORK:
        return state
    opened = session.host.clock()
    with (
        workers(session.run.environment).expand() as jobs,
        scratch(session.run.logs, prefix="early-") as folder,
    ):
        if jobs == 1:
            return state
        paths = FrozenOrderedDict.of_pairs(
            (each.name, folder / f"{number}.json")
            for number, each in enumerate(separate)
        )
        tasks: FrozenOrderedDict[str, Task[None]] = FrozenOrderedDict.of_pairs(
            (
                each.name,
                partial(
                    started_early,
                    selection=each,
                    path=path,
                    state=state,
                    session=session,
                ),
            )
            for each in separate
            if (path := paths.get(each.name)) is not None
        )
        statuses = Workers(folder=folder / "slots", size=jobs).run(
            tasks,
            stages=FrozenList(None),
            output=Output(write=session.host.write, tell=session.host.tell),
        )
        finished_early = FrozenList.of(
            item for item in paths.items() if statuses.get(item[0]) == 0
        )
        reading = streamed(finished_early) >> early_at ^ FrozenList
        early = raised(reading > runtime.run(core_limit=1))
    seconds = session.host.clock() - opened
    spent = amend(
        state.spent,
        to(Spent, checks_seconds=state.spent.checks_seconds + seconds),
    )
    return amend(
        state,
        to(State, early=FrozenOrderedDict.of_pairs(early), spent=spent),
    )


def declared_test_environment(run: Run) -> FrozenOrderedDict[str, str]:
    environment = run.environment
    fixtures = (*run.test_file_variables, *run.test_trees)
    return FrozenOrderedDict(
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
    )


@do
def command_checked(
    state: State,
    *,
    planned: Planned[CommandCheck],
    session: Session,
) -> Steps[State, Unmeasured, Services]:
    check = planned.declared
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
    told = reported(session, state=state, results=planned.results)
    scopes = planned.scopes
    if not scopes:
        return told
    command = pinned_command(session.host, context=project.context, check=check)
    ran = yield from measured(
        commanded(context=project.context, check=check, command=command)
    )
    reached = Reached(
        name=check.name,
        checking=checking,
        scopes=scopes,
        kind="command",
        manifest=check.manifest,
    )
    done = yield from concluded(session, state=told, reached=reached, ran=ran)
    return done


def state_status(state: State) -> RunStatus:
    return run_status(state.statuses, errors=state.errors)


def unrecorded(
    session: Session,
    *,
    state: State,
) -> Effect[State, Unmeasured, Services]:
    planned = plan(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
        evidence=None,
    )
    steps = FrozenList(
        *(
            partial(checked, planned=each, session=session)
            for each in planned.checks
        ),
        *(
            partial(command_checked, planned=each, session=session)
            for each in planned.command_checks
        ),
    )
    begun: Effect[State, Unmeasured, Services] = settled(Ok(state))
    return reduce(followed, steps, begun)


type Advance = Callable[[State], Effect[State, Unmeasured, Services]]


def followed(
    done: Effect[State, Unmeasured, Services],
    advance: Advance,
) -> Effect[State, Unmeasured, Services]:
    return done >> advance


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
    counted = amend(
        state,
        to(
            State,
            spent=amend(
                state.spent,
                to(
                    Spent,
                    units_reused=state.spent.units_reused
                    + len(selection.settled),
                ),
            ),
        ),
    )
    return reported(session, state=counted, results=results)


@do
def executed_selection(
    state: State,
    selection: execution.Selection[Declaration],
    /,
    *,
    session: Session,
) -> Steps[Reply[State], Unmeasured, Services]:
    scopes = FrozenList.of(Scoped(keyed=item) for item in selection.pending)
    started = session.host.clock()
    match check := selection.check:
        case Check():
            done = yield from checked(
                state,
                planned=Planned(
                    declared=check, scopes=scopes, results=FrozenList()
                ),
                session=session,
            )
        case CommandCheck():
            done = yield from command_checked(
                state,
                planned=Planned(
                    declared=check, scopes=scopes, results=FrozenList()
                ),
                session=session,
            )
        case _:
            assert_never(check)
    spent = amend(
        done.spent,
        to(
            Spent,
            checks_seconds=done.spent.checks_seconds
            + session.host.clock()
            - started,
            units_run=done.spent.units_run + len(selection.pending),
        ),
    )
    return Reply(
        state=amend(
            done, to(State, completed=FrozenList(), audit=None, spent=spent)
        ),
        completed=done.completed,
        audit=done.audit,
    )


@stateful
class Due:
    library: Opened
    program: execution.Program[Declaration]
    selected: execution.Inspection[Declaration]

    @property
    def pending(self) -> FrozenList[execution.Selection[Declaration]]:
        return FrozenList.of(
            each for each in self.selected.selections if each.pending
        )


def due_of(state: State) -> Due | None:
    match state.library, state.program:
        case Opened() as library, execution.Program() as program:
            selected = Checks(keys=library.keys).select(program)
            return Due(library=library, program=program, selected=selected)
        case _:
            return None


@do
def executed_checks(
    session: Session,
    *,
    state: State,
    due: Due,
) -> Steps[State, Unmeasured, Services]:
    store = (
        private_outcomes(session.repo.value, name=session.run.logs.parent.name)
        if session.run.selection.mode == "queue"
        and isinstance(session.repo, Ok)
        else None
    )
    started = session.host.clock()
    checks = Checks(keys=due.library.keys, clock=session.host.clock)
    run = yield from checks.execute(
        due.program,
        selected=due.selected,
        initial=state,
        driver=Driver(
            present=partial(presented, session=session, library=due.library),
            execute=partial(executed_selection, session=session),
            recheck=partial(timed_recheck, session=session),
        ),
        store=store,
    )
    measurements.spent(
        run.state.spent,
        execute_seconds=session.host.clock() - started,
        refresh_seconds=run.refresh_seconds,
    )
    previous = run.state.indexing
    indexing = (
        Indexing(
            refreshes=previous.refreshes + 1,
        )
        if run.refresh_seconds is not None
        else previous
    )
    errors = (
        FrozenList.of(map(refused, run.refusals))
        if state_status(run.state) == "passed"
        else run.state.errors
    )
    return amend(
        run.state,
        to(
            State,
            written=FrozenList.of(run.written),
            coverage=run.coverage,
            indexing=indexing,
            errors=errors,
        ),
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
    failed = completed(notes.notes_shared(repo, environment=remote.environment))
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
    failed = completed(
        notes.notes_fetched(repo, environment=remote.environment)
    )
    complained(remote.tell, failed=failed)
    status = launch(unfetched=failed)
    if remote.mode == "verify" or share is Sharing.LOCAL_ONLY:
        return status
    return max(status, unshared(repo, remote=remote))


def unread(unfetched: NoteFailure | None, *, run: Run) -> FrozenList[str]:
    if run.selection.mode not in {"queue", "verify"} or unfetched is None:
        return FrozenList()
    return FrozenList(UNFETCHED)


@do
def finished(
    session: Session,
    *,
    state: State,
) -> Steps[int, OSError | Malformed]:
    status = state_status(state)
    step = Step(
        project=session.run.project.as_posix(),
        stage=session.run.selection.stage,
    )
    if (
        status == "passed"
        and session.run.selection.mode in {"run", "queue"}
        and session.host.journal is not None
    ):
        journal = session.host.journal
        if state.coverage is not None:
            _ = yield from librarian.shell.execution.record(
                step,
                run=journal.run,
                folder=journal.temp,
                coverage=state.coverage,
            )
    if (
        status == "passed"
        and session.run.selection.mode == "queue"
        and session.run.environment.get(queue_evidence.DIRECTORY)
    ):
        _ = yield from queue_evidence.write_keys(
            queue_evidence.part_file(session.run.logs.parent, step=step),
            commit=session.run.environment.get("GITHUB_SHA", ""),
            keys=state.written,
        )
    emit(
        session.host.write,
        record=RunResult(
            status=status,
            errors=FrozenList.of(state.errors),
            logs=str(session.run.logs),
            indexing=state.indexing,
        ),
    )
    return exit_code(status)


def surveyed(session: Session, *, state: State) -> Plan:
    if state.errors:
        return Plan(errors=state.errors)
    match state.library, state.program:
        case Opened() as library, execution.Program() as program:
            inspected = Checks(keys=library.keys).verify(
                program,
                proof=verification.Verify(executions=session.host.accepted),
            )
            if inspected.refusals:
                return Plan(
                    errors=FrozenList.of(map(refused, inspected.refusals))
                )
            evidence = Evidence(
                part=library.part,
                selections=FrozenOrderedDict.of_pairs(
                    (item.name, item) for item in inspected.selections
                ),
            )
        case _:
            return Plan(errors=FrozenList(unverifiable(session.run.project)))
    return plan(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
        evidence=evidence,
    )


@do
def verified(
    session: Session,
    *,
    state: State,
) -> Steps[int, OSError | Malformed]:
    planned = surveyed(session, state=state)
    journal = session.host.journal
    if session.host.accepted and journal is not None and state.plan is not None:
        _ = yield from receipts.write_expected(
            receipts.projection(journal.temp, project=session.run.project),
            coverage=state.plan.coverage(),
            audited=state.plan.audited_keys(),
        )
    every = (*planned.checks, *planned.command_checks)
    results = FrozenList.of(
        result for check in every for result in check.results
    )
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
    checked = amend(state, to(State, errors=planned.errors))
    status = yield from finished(
        session, state=reported(session, state=checked, results=results)
    )
    return status


@do
def carried(
    session: Session,
    *,
    state: State,
    due: Due | None,
    started: int,
) -> Steps[int, Unmeasured, Services]:
    work = (
        executed_checks(session, state=state, due=due)
        if due is not None
        else unrecorded(session, state=state)
    )
    done = yield from measurements.traced(
        work,
        run=session.run,
        repo=session.repo,
        status_of=state_status,
        started=started,
    )
    status = yield from finished(session, state=done)
    return status


def ran_checks(session: Session, *, state: State) -> int:
    if errors := state.errors + selection_errors(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
    ):
        refusing = finished(
            session, state=amend(state, to(State, errors=errors))
        )
        return raised(refusing > runtime.run(core_limit=1))
    started = time_ns()
    due = due_of(state)
    begun = (
        side_by_side(state, pending=due.pending, session=session)
        if due is not None
        else state
    )
    carrying = carried(session, state=begun, due=due, started=started)
    return raised(carrying > runtime.run(core_limit=1))


@do
def library_of(
    started: Run,
    *,
    repo: Result[Repository, GitFailure],
) -> Steps[Opened | NoLibrarian | str, OSError | Malformed]:
    project = started.project
    match repo:
        case Ok(found):
            match (
                yield from opened(
                    project,
                    root=top(found),
                    environment=started.environment,
                )
            ):
                case Opened() | NoLibrarian() as library:
                    return library
                case failed:
                    return unopened(started.project, failed=failed)
        case _:
            return NoLibrarian(project=project)


@do
def inputs_of(
    session: Session,
    *,
    project: Project,
    library: Opened,
    declarations: OrderedMapping[str, Declaration],
) -> Steps[Requests, Never, Scope]:
    every = FrozenList.of(checkings_of(session, project=project))
    selected = chosen_checkings(session, project=project, every=every)
    chosen = yield from requests(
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

    return amend(
        chosen,
        to(
            Requests,
            known=FrozenOrderedDict.of_pairs(
                (name, request)
                for name, check in declarations.items()
                if (request := request_for(name, check)) is not None
            ),
        ),
    )


def bindings(
    session: Session,
    *,
    project: Project,
) -> Result[FrozenOrderedDict[str, Declaration], FrozenList[str]]:
    selection = session.run.selection
    offered = FrozenList[Declaration](
        *session.declared.checks, *project.command_checks.entries
    )
    names = (declared_name(project.language, check=check) for check in offered)
    if repeated := (names ^ duplicated(at_most=1)):
        return Err(
            FrozenList.of(
                f"duplicate check definition: {name}" for name in repeated
            )
        )
    selected = FrozenList[Declaration](
        *chosen_checks(selection, checks=session.declared.checks),
        *chosen_command_checks(
            selection, command_checks=project.command_checks.entries
        ),
    )
    return Ok(
        FrozenOrderedDict.of_pairs(
            (declared_name(project.language, check=check), check)
            for check in selected
        )
    )


def definitions(
    declarations: OrderedMapping[str, Declaration],
    *,
    selected: Requests,
) -> OrderedMapping[str, execution.Definition[Declaration]]:
    return FrozenOrderedDict.of_pairs(
        (name, execution.Definition[Declaration](check=check, request=request))
        for name, check in declarations.items()
        if (request := selected.known.get(name)) is not None
    )


@do
def initial(
    session: Session,
    *,
    project: Project,
    errors: OrderedSequence[str],
) -> Steps[State, OSError | Malformed, Scope]:
    match defined := bindings(session, project=project):
        case Err(problems):
            return State(
                project=project,
                library=None,
                program=None,
                errors=FrozenList(*errors, *problems),
            )
        case Ok(named):
            bound = yield from bound_state(
                session, project=project, errors=errors, named=named
            )
            return bound
        case _:
            assert_never(defined)


@do
def bound_state(
    session: Session,
    *,
    project: Project,
    errors: OrderedSequence[str],
    named: OrderedMapping[str, Declaration],
) -> Steps[State, OSError | Malformed, Scope]:
    started = session.run
    mode = started.selection.mode
    found = yield from library_of(started, repo=session.repo)
    indexing = Indexing(refreshes=1)
    match found:
        case Opened() as opened_library:
            profile = session.host.profile
            library = amend(
                opened_library,
                to(
                    Opened,
                    enforced=FrozenOrderedSet.of(
                        (profile,)
                        if profile is not None
                        else declared_profiles(session)
                    ),
                ),
            )
            selected = yield from inputs_of(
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
                errors=FrozenList(
                    *errors,
                    *selected.unknown,
                    *map(refused, program.plan.refusals),
                ),
                indexing=indexing,
            )
        case NoLibrarian() if mode not in {"verify", "queue"}:
            _ = session.host.tell(unkept(started.project))
            return State(
                project=project,
                library=None,
                program=None,
                errors=FrozenList.of(errors),
            )
        case NoLibrarian():
            failed = unverifiable(started.project)
        case failed:
            pass
    return State(
        project=project,
        library=None,
        program=None,
        errors=FrozenList(*errors, failed),
    )


@stateful
class Prepared:
    session: Session
    project: Project
    input_error: str | None
    seconds: float = 0


@do
def prepared(started: Run, *, host: Host) -> Steps[Prepared, Never]:
    opened = host.clock()
    repo = repository(started.project)
    project = project_of(started, context=context_of(started))
    commands = chosen_command_checks(
        started.selection, command_checks=project.command_checks.entries
    )
    context = amend(
        project.context,
        to(
            Context,
            commands=FrozenList.of(check.command for check in commands),
        ),
    )
    offered = yield from declared(started, context=context)
    selected = chosen_checks(started.selection, checks=offered.checks)
    inputs = (
        (yield from test_inputs_of(started).merged())
        if any(check.name == "test" for check in selected)
        else None
    )
    identity = (
        (
            yield from installed_identity(
                top(repo.value), language=started.package.language
            )
        )
        if isinstance(repo, Ok) and started.home == packaged_pins()
        else None
    )
    session = Session(
        run=started,
        host=host,
        declared=offered,
        repo=repo,
        test_inputs=None if isinstance(inputs, InputMissing) else inputs,
        installed_standards=identity,
    )
    return Prepared(
        session=session,
        project=project,
        input_error=inputs.message
        if isinstance(inputs, InputMissing)
        else None,
        seconds=host.clock() - opened,
    )


def aggregate_mutations(
    session: Session,
    *,
    project: Project,
    library: Opened,
) -> Effect[Batch, Never, Scope]:
    selection = amend(session.run.selection, to(Selection, mode="mutate"))
    mutation = amend(
        session,
        to(
            Session,
            run=amend(session.run, to(Run, selection=selection)),
            test_inputs=None,
        ),
    )
    every = FrozenList.of(checkings_of(mutation, project=project))
    return keyed(
        chosen_checkings(mutation, project=project, every=every),
        growing=growing_of(mutation, library=library, checkings=every),
    )


@record
class PlanKeys:
    verification: FrozenOrderedSet[str]
    mutations: FrozenOrderedSet[str]
    coverage: Coverage
    audited: FrozenOrderedSet[str]
    eligibility: Eligibility


@do
def plan_keys(
    started: Run,
    *,
    host: Host,
) -> Steps[PlanKeys | FrozenList[str], OSError | Malformed, Scope]:
    found = yield from prepared(started, host=host)
    session, project = found.session, found.project
    snapshot = project.context.snapshot
    git_error = snapshot.error.message if isinstance(snapshot, Err) else None
    declared = selection_errors(
        started.selection, project=project, checks=session.declared.checks
    )
    errors = declared + FrozenList.of(
        error for error in (found.input_error, git_error) if error is not None
    )
    if errors:
        return errors
    state = yield from initial(session, project=project, errors=errors)
    if state.errors:
        return state.errors
    match state.library, state.plan:
        case Opened() as library, verification.Plan() as work:
            pass
        case _:
            return FrozenList(unverifiable(started.project))
    mutations = yield from aggregate_mutations(
        session, project=project, library=library
    )
    if mutations.unknown:
        return mutations.unknown
    return PlanKeys(
        verification=FrozenOrderedSet.of(work.keys()),
        coverage=work.coverage(),
        audited=FrozenOrderedSet.of(work.audited_keys()),
        mutations=FrozenOrderedSet.of(mutations.plan.keys()),
        eligibility=eligibility(work),
    )


def run(
    started: Run,
    *,
    host: Host,
    unfetched: NoteFailure | None = None,
) -> int:
    ready = value(prepared(started, host=host) > runtime.run(core_limit=1))
    return run_prepared(ready, unfetched=unfetched)


def run_prepared(found: Prepared, *, unfetched: NoteFailure | None) -> int:
    session, project = found.session, found.project
    started = session.run
    unread_errors = unread(unfetched, run=started)
    snapshot = project.context.snapshot
    errors = (
        unread_errors + FrozenList(snapshot.error.message)
        if started.selection.mode == "queue" and isinstance(snapshot, Err)
        else unread_errors
    )
    if found.input_error is not None:
        _ = session.host.tell(f"{found.input_error}\n")
        refusing = finished(
            session,
            state=State(
                project=project,
                library=None,
                program=None,
                errors=errors + FrozenList(found.input_error),
            ),
        )
        return raised(refusing > runtime.run(core_limit=1))
    opened = session.host.clock()
    planning = initial(session, project=project, errors=errors)
    planned = raised(planning > runtime.run(core_limit=1))
    state = amend(
        planned,
        to(
            State,
            spent=measurements.Spent(
                prepare_seconds=found.seconds,
                plan_seconds=session.host.clock() - opened,
            ),
        ),
    )
    if started.selection.mode != "verify":
        return ran_checks(session, state=state)
    return raised(verified(session, state=state) > runtime.run(core_limit=1))
