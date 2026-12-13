from contextlib import nullcontext
from dataclasses import field, replace
from functools import partial, reduce
from os import pathsep
from pathlib import Path, PurePosixPath
from typing import Final, Protocol, assert_never, final
lazy from collections.abc import Callable, Mapping, Sequence

from librarian.core.keys import Tool
from librarian.core.tree import RepoPath, parse_path
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result
lazy import pygit2
lazy from librarian.core.keys import Key, Version

from checks.base.values import (
    Failed,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
    status_name,
)
from checks.plan.attribution import Attributed, attributed, passed
from checks.plan.budget import (
    CEILING,
    UNMEASURED,
    batch_room,
    batched,
    budget_of,
    lasted_after,
    over_budget,
    scaled_budget,
)
from checks.plan.command_checks import argv, keying_of
from checks.plan.declaration import (
    Command,
    PerDefinition,
    ProgramLookup,
    UnreadableError,
    Whole,
    program_path,
)
from checks.plan.reads import Claims, Covered, Grain, Matching, TestRuns, named
from checks.plan.results import (
    PASSING,
    CheckResult,
    CommandCheckResult,
    Judged,
    LanguageCheckResult,
    Logged,
    LoggedRun,
    exit_code,
    run_status,
    status_of,
)
from checks.plan.selection import (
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
from checks.plan.verdicts import explained, verdict_of
from checks.runtime import durations, notes, pool, process
from checks.runtime.budget import OverBudgetError, bounded
from checks.runtime.git import (
    blob_at,
    changed_since,
    first_parent,
    repository,
    resolved,
    top,
)
from checks.runtime.holds import (
    TOOLCHAIN,
    Batch,
    Claim,
    Claiming,
    InTree,
    NoLibrarian,
    Opened,
    Outside,
    claimed_of,
    claims_of,
    definitions_in,
    files_in,
    keyed,
    opened,
    owner_in,
    pins_of,
    refreshed,
    shipped_digests,
    shipped_paths,
    test_paths,
    tester_in,
    touched_by,
    untracked_named,
)
from checks.runtime.keying import context_of, declared, project_of
from checks.runtime.overreach import Gated, Own, Parent, overreached
from checks.runtime.pins import PINS, decode_pins
from checks.runtime.stream import RunResult, check_line, emit
lazy from checks.base.git_index import GitFailure
lazy from checks.base.sides import Files, Side
lazy from checks.plan.attribution import Owner, Untracked
lazy from checks.plan.command_checks import CommandCheck
lazy from checks.plan.declaration import (
    Check,
    Context,
    Definition,
    Tools,
    WholeStep,
)
lazy from checks.plan.reads import Keyed, Keying, Passes, Subject, Unit, Wanted
lazy from checks.plan.results import Status
lazy from checks.plan.selection import Mode, Project, Scoped
lazy from checks.runtime.git import Repository
lazy from checks.runtime.holds import Place
lazy from checks.runtime.keying import Declared
lazy from checks.runtime.notes import Failure
lazy from checks.runtime.package import Run

UNSTORED: Final = "passes not stored"
UNFETCHED: Final = (
    "could not fetch recorded passes; fix: give this checkout access to"
    " origin's refs/notes/checks"
)
UNREAD: Final = (
    "could not read recorded passes; fix: verify in a Git worktree whose"
    " refs/notes/checks is a notes ref"
)
NOTHING_FAILED: Final[Attributed[Subject]] = Attributed(
    failed=FrozenOrderedDict(), unplaced=FrozenList()
)


def unkept(project: str) -> str:
    return (
        f"librarian has no store for {project}, so every check runs and no"
        " pass is recorded; fix: run the checks in a Git checkout with"
        " librarian installed\n"
    )


def unverifiable(project: str) -> str:
    return (
        f"librarian has no store for {project}, so no pass can be looked up;"
        " fix: install librarian and run `librarian refresh` in the checkout"
    )


def unopened(project: str, *, failed: object) -> str:
    return (
        f"librarian could not key {project}: {failed}; fix: repair the path"
        " or package librarian names, then run the checks again"
    )


@final
@record
class Host:
    interpreter: str | None
    clock: Callable[[], float]
    write: Callable[[str], object]
    tell: Callable[[str], object]
    ceiling: int = CEILING


@final
@record
class Session:
    run: Run
    host: Host
    declared: Declared
    repo: Result[Repository, GitFailure]
    recorded: FrozenOrderedSet[str]
    durations: Path


@final
@record
class Remote:
    folder: str
    mode: Mode
    environment: Mapping[str, str]
    tools: Tools
    tell: Callable[[str], object]


@final
@record
class Lookup:
    keys: FrozenList[str] | None = field(default_factory=FrozenList)
    fetched: bool = True


@final
@record
class State:
    project: Project
    library: Opened | None
    units: FrozenOrderedDict[str, FrozenList[Keyed[Subject, Key]]]
    errors: FrozenList[str]
    statuses: FrozenList[Status] = field(default_factory=FrozenList)
    written: FrozenList[str] = field(default_factory=FrozenList)
    lasted: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict
    )


@final
@record
class Ran:
    verdict: Verdict
    logged: Logged | None = None


@final
@record
class Reached:
    name: str
    claiming: Claiming
    scopes: FrozenList[Scoped]
    result: type[LanguageCheckResult | CommandCheckResult]


@final
@record
class Batching:
    check: Check
    claiming: Claiming
    jobs: int


def repository_root(session: Session) -> Path | None:
    match session.repo:
        case Ok(found):
            return Path(top(found))
        case _:
            return None


def place_of(check: Check, *, root: Path | None, home: Path) -> Place:
    if root is None or home.resolve().is_relative_to(root.resolve()):
        return InTree()
    match resolved(str(home), revision="HEAD"):
        case str() as commit:
            shipped = shipped_digests(check.shipped, home=home)
            return Outside(commit=commit, shipped=shipped)
        case None:
            return InTree()


def claiming_of(
    check: Check, *, language: str, root: Path | None, home: Path
) -> Claiming:
    return Claiming(
        check=check_name(language, check=check.name),
        keying=check.keying,
        tools=check.tools,
        checkers=check.checkers,
        toolchain=check.toolchain,
        shipped=shipped_paths(check.shipped, root=root),
        side=check.side,
        place=place_of(check, root=root, home=home),
    )


def command_claiming(check: CommandCheck, *, language: str) -> Claiming:
    return Claiming(
        check=command_check_name(language, check=check),
        keying=keying_of(check),
        tools=check.tools,
        checkers=FrozenList(),
    )


def covered(path: str, /, *, files: Files, side: Side | None) -> bool:
    return files.side(path) == side if side is not None else files.holds(path)


def wanted_of(keying: Keying, *, otherwise: Wanted) -> Wanted:
    match keying:
        case (
            Claims(files=Matching(wanted=wanted))
            | TestRuns(files=Matching(wanted=wanted))
            | Covered(files=Matching(wanted=wanted))
        ):
            return wanted
        case _:
            return otherwise


def claims(
    session: Session, *, library: Opened, claiming: Claiming
) -> FrozenList[Claim]:
    return claims_of(
        claiming,
        library=library,
        files=files_in(
            library.keys.tree,
            part=library.part,
            wanted=wanted_of(
                claiming.keying,
                otherwise=partial(
                    covered, files=session.run.package.files, side=claiming.side
                ),
            ),
        ),
        pins=pins_of(
            claiming.tools,
            pins=session.run.pins,
            toolchain=session.declared.toolchain
            if claiming.toolchain
            else None,
        ),
    )


@final
@record
class Owned:
    claiming: Claiming
    claim: Claim


def owned_claims(
    session: Session, *, library: Opened, claimings: Sequence[Claiming]
) -> FrozenList[Owned]:
    return FrozenList(
        Owned(claiming=claiming, claim=claim)
        for claiming in claimings
        for claim in claims(session, library=library, claiming=claiming)
    )


def by_check(
    batch: Batch, *, claimings: Sequence[Claiming]
) -> FrozenOrderedDict[str, FrozenList[Keyed[Subject, Key]]]:
    return FrozenOrderedDict(
        (
            claiming.check,
            FrozenList(
                each
                for each in batch.keyed
                if each.unit.check == claiming.check
            ),
        )
        for claiming in claimings
    )


def own_tools(claiming: Claiming) -> FrozenOrderedSet[Tool]:
    return FrozenOrderedSet((
        *map(Tool, claiming.tools),
        *((TOOLCHAIN,) if claiming.toolchain else ()),
    ))


def gated_of(owned: Owned, *, library: Opened) -> Gated:
    claim = owned.claim
    declared = replace(claim, keying=owned.claiming.keying)
    found = claimed_of(claim, keys=library.keys)
    own = claimed_of(declared, keys=library.keys)
    return Gated(
        unit=f"{claim.run.check} {named(claim.subject)}",
        run=found.run,
        reads=found.reads,
        own=Own(
            reads=FrozenOrderedSet(own.reads), tools=own_tools(owned.claiming)
        ),
    )


def overreaching(
    owned: Sequence[Owned], *, library: Opened, parent: Parent
) -> FrozenList[str]:
    touched = partial(touched_by, session=library.keys.session)
    return FrozenList(
        line
        for each in owned
        if (
            line := overreached(
                gated_of(each, library=library), parent=parent, touched=touched
            )
        )
        is not None
    )


def parent_pins(
    session: Session, *, commit: pygit2.Commit, root: Path
) -> FrozenOrderedDict[Tool, Version]:
    home = Path(session.run.home).resolve()
    text = (
        blob_at(commit, path=(home / PINS).relative_to(root).as_posix())
        if home.is_relative_to(root)
        else None
    )
    found = decode_pins(text.decode()) if text is not None else None
    pins = found.value if isinstance(found, Ok) else session.run.pins
    return pins_of(
        FrozenList(pins.versions()),
        pins=pins,
        toolchain=session.declared.toolchain,
    )


def parent_of(session: Session) -> Parent | None:
    match session.repo:
        case Ok(repo):
            pass
        case _:
            return None
    commit = first_parent(repo)
    if commit is None:
        return None
    root = Path(top(repo)).resolve()
    return Parent(
        paths=FrozenOrderedSet(
            path
            for changed in changed_since(repo, commit=commit)
            if isinstance(path := parse_path(changed), RepoPath)
        ),
        pins=parent_pins(session, commit=commit, root=root),
    )


def overreach_of(
    session: Session, *, owned: Sequence[Owned], library: Opened
) -> FrozenList[str]:
    if session.run.selection.mode != "verify":
        return FrozenList()
    match parent_of(session):
        case Parent() as parent:
            return overreaching(owned, library=library, parent=parent)
        case _:
            return FrozenList()


def claimings_of(session: Session, *, project: Project) -> FrozenList[Claiming]:
    language = project.language
    selection = session.run.selection
    return FrozenList((
        *(
            claiming_of(
                check,
                language=language,
                root=repository_root(session),
                home=Path(session.run.home),
            )
            for check in chosen_checks(
                selection, checks=session.declared.checks
            )
            if not isinstance(check.run, Verdict)
        ),
        *(
            command_claiming(check, language=language)
            for check in chosen_command_checks(
                selection, command_checks=project.command_checks.entries
            )
        ),
    ))


def log_of(context: Context, *, name: str) -> str:
    return str(Path(context.logs, f"{name}.log"))


def logged(log: str) -> str:
    return Path(log).read_bytes().decode(errors="replace")


def missing_of(context: Context, *, command: Command) -> str | None:
    program, *_ = command.argv
    found = context.tools.locate(
        ProgramLookup(program=program_path(command), environment=command.env)
    )
    return None if found else program


def commanded(
    host: Host, *, context: Context, name: str, command: Command
) -> Ran:
    missing = missing_of(context, command=command)
    if missing is not None:
        return Ran(
            verdict=Verdict(
                status=Skipped(
                    reason=Reason(
                        text=f"{missing} not installed",
                        fix=f"install {missing}",
                    )
                )
            )
        )
    log = log_of(context, name=name)
    started = host.clock()
    status = process.logged(context.tools, command=command, log=log)
    verdict = verdict_of(status)
    return Ran(
        verdict=explained(verdict, log=logged(log)),
        logged=Logged(log=log, seconds=host.clock() - started),
    )


def stepped(host: Host, *, context: Context, name: str, run: WholeStep) -> Ran:
    log = log_of(context, name=name)
    Path(log).touch()
    started = host.clock()
    verdict = run(context)
    match verdict.status:
        case Skipped():
            return Ran(verdict=verdict)
        case Passed() | Failed() | Flaky():
            return Ran(
                verdict=explained(verdict, log=logged(log)),
                logged=Logged(log=log, seconds=host.clock() - started),
            )
        case _:
            assert_never(verdict.status)


@final
@record
class Chosen:
    selected: FrozenList[str]
    definitions: FrozenList[Definition] = field(default_factory=FrozenList)


def executed(
    host: Host, *, context: Context, check: Check, chosen: Chosen
) -> Ran:
    started = host.clock()
    try:
        return attempted(host, context=context, check=check, chosen=chosen)
    except UnreadableError as unreadable:
        return Ran(
            verdict=Verdict(status=Failed(reason=Reason(text=str(unreadable)))),
            logged=Logged(
                log=log_of(context, name=check.name),
                seconds=host.clock() - started,
            ),
        )


def attempted(
    host: Host, *, context: Context, check: Check, chosen: Chosen
) -> Ran:
    match check.run:
        case Command() as command:
            placed = replace(
                command,
                env=context.environment | command.env,
                cwd=str(Path(context.project, command.cwd)),
            )
            return commanded(
                host, context=context, name=check.name, command=placed
            )
        case Verdict() as verdict:
            return Ran(verdict=verdict)
        case Whole(run=run):
            return stepped(host, context=context, name=check.name, run=run)
        case PerDefinition(run=run):
            return stepped(
                host,
                context=context,
                name=check.name,
                run=partial(run, definitions=chosen.definitions),
            )
        case step:
            return stepped(
                host,
                context=context,
                name=check.name,
                run=partial(step, selected=chosen.selected),
            )


def pinned_command(
    host: Host, *, context: Context, check: CommandCheck
) -> Command:
    pinned = context.environment | context.pins.versions()
    path = pinned.get("PATH", "")
    env = (
        pinned
        | FrozenOrderedDict({"PATH": f"{host.interpreter}{pathsep}{path}"})
        if host.interpreter
        else pinned
    )
    return Command(
        argv=argv(check, pins=context.pins), env=env, cwd=context.project
    )


def budgeted(
    session: Session,
    *,
    budget: int,
    log: str,
    attempt: Callable[[], Ran],
    measure: bool = False,
) -> Ran:
    started = session.host.clock()
    try:
        with bounded(budget):
            return attempt()
    except OverBudgetError:
        seconds = session.host.clock() - started
        logged = Logged(log=log, seconds=seconds)
        told = over_budget(round(seconds), budget=budget, log=log)
        return over(logged, told=told, measure=measure)


def over(logged: Logged, *, told: str, measure: bool) -> Ran:
    if measure:
        unmeasured(logged.log, told=told)
        return Ran(verdict=Verdict(status=Passed()), logged=logged)
    return Ran(
        verdict=Verdict(status=Failed(reason=Reason(text=told))), logged=logged
    )


def unmeasured(log: str, *, told: str) -> None:
    with Path(log).open("a", encoding="utf-8") as written:
        _ = written.write(f"{UNMEASURED}: {told}\n")


def timed(session: Session, *, state: State, name: str, ran: Ran) -> State:
    seconds = ran.logged.seconds if ran.logged is not None else None
    status = status_name(ran.verdict.status)
    lasted = lasted_after(
        state.lasted, name=name, seconds=seconds, status=status
    )
    if lasted is None:
        return state
    durations.remember(session.durations, lasted=lasted)
    return replace(state, lasted=lasted)


def result(
    session: Session, *, reached: Reached, ran: Ran, scoped: Scoped
) -> CheckResult:
    verdict = credited(ran.verdict, scope=scoped.scope)
    status = declared_status(verdict)
    return reached.result(
        language=session.run.package.language,
        check=reached.name,
        scope=scoped.scope,
        key=scoped.key,
        decision=(
            LoggedRun(status=status, logged=ran.logged)
            if ran.logged is not None
            else Judged(status=status)
        ),
        findings=FrozenList(verdict.findings),
    )


def found_in(
    path: PurePosixPath,
    /,
    *,
    owner: Owner[Subject],
    part: PurePosixPath,
    line: int | None,
) -> FrozenList[Subject] | Untracked:
    return owner(part / path, line=line)


def owner_of(library: Opened, *, owner: Owner[Subject]) -> Owner[Subject]:
    return partial(
        found_in, owner=owner, part=PurePosixPath(*library.part.path.parts)
    )


def recorded_after(
    ran: Sequence[Keyed[Subject, Key]], *, after: Mapping[Unit[Subject], Key]
) -> FrozenList[Keyed[Subject, Key]]:
    return FrozenList(
        replace(each, key=key)
        for each in ran
        if (key := after.get(each.unit)) is not None
    )


def proven(
    claiming: Claiming,
    *,
    library: Opened,
    verdict: Verdict,
    ran: Sequence[Keyed[Subject, Key]],
    after: Mapping[Unit[Subject], Key],
) -> FrozenList[Keyed[Subject, Key]]:
    passing = status_name(declared_status(verdict)) in PASSING
    units = (
        recorded_after(ran, after=after)
        if isinstance(claiming.keying, TestRuns)
        else ran
    )
    match claiming.keying:
        case Claims(grain=grain):
            owner = owner_in(library.keys, grain=grain)
        case Covered():
            owner = owner_in(library.keys, grain=Grain.SYMBOL)
        case TestRuns():
            owner = tester_in(library.keys)
        case _:
            return (
                passed(ran, after=after, attributed=NOTHING_FAILED)
                if passing
                else FrozenList()
            )
    placed = attributed(verdict.findings, owner=owner_of(library, owner=owner))
    if not passing and not placed.failed:
        return FrozenList()
    return passed(units, after=after, attributed=placed)


def notes_of(
    found: Sequence[Keyed[Subject, Key]],
) -> FrozenList[tuple[str, str]]:
    return FrozenList(
        (each.key, f"{each.unit.check} {named(each.unit.subject)}")
        for each in found
    )


def remembered(
    session: Session, *, state: State, reached: Reached, ran: Ran
) -> State:
    library = state.library
    repo = session.repo
    ran_units = FrozenList(
        scoped.keyed for scoped in reached.scopes if scoped.keyed is not None
    )
    if library is None or isinstance(repo, Err) or not ran_units:
        return state
    match refreshed(library):
        case Opened() as fresh:
            pass
        case failed:
            project = session.run.project
            return replace(
                state,
                errors=state.errors
                + FrozenList((unopened(project, failed=failed),)),
            )
    after = keyed(
        claims(session, library=fresh, claiming=reached.claiming),
        keys=fresh.keys,
    )
    found = proven(
        reached.claiming,
        library=fresh,
        verdict=ran.verdict,
        ran=ran_units,
        after=FrozenOrderedDict((each.unit, each.key) for each in after.keyed),
    )
    kept = notes.record(
        repo.value,
        message=f"{session.run.package.language} {reached.name}",
        passes=notes_of(found),
    )
    return replace(state, library=fresh, written=state.written + kept)


def reported(
    session: Session, *, state: State, results: Sequence[CheckResult]
) -> State:
    for told in results:
        emit(session.host.write, record=check_line(told))
    return replace(
        state,
        statuses=state.statuses
        + FrozenList(status_of(told.decision) for told in results),
    )


def concluded(
    session: Session, *, state: State, reached: Reached, ran: Ran
) -> State:
    results = FrozenList(
        result(session, reached=reached, ran=ran, scoped=scoped)
        for scoped in reached.scopes
    )
    told = reported(
        session,
        state=timed(session, state=state, name=reached.name, ran=ran),
        results=results,
    )
    return remembered(session, state=told, reached=reached, ran=ran)


def passes_of(session: Session, *, state: State, check: str) -> Passes | None:
    if state.library is None:
        return None
    units = state.units.get(check, FrozenList())
    return Passes(
        keyed=units,
        recorded=FrozenOrderedSet(
            each.key
            for each in units
            if notes.note_name(each.key) in session.recorded
        ),
    )


def subjects_in(scopes: Sequence[Scoped]) -> FrozenList[Subject]:
    return FrozenList(
        scoped.keyed.unit.subject
        for scoped in scopes
        if scoped.keyed is not None
    )


def chosen_of(
    check: Check, *, state: State, scopes: Sequence[Scoped]
) -> Chosen:
    match check.keying, state.library:
        case TestRuns(), Opened(part=part):
            return Chosen(selected=test_paths(subjects_in(scopes), part=part))
        case TestRuns(), _:
            return Chosen(selected=FrozenList())
        case Covered(), Opened(part=part):
            return Chosen(
                selected=FrozenList(),
                definitions=definitions_in(subjects_in(scopes), part=part),
            )
        case _:
            return Chosen(selected=state.project.members)


def budget_for(
    session: Session, *, state: State, check: Check, chosen: Chosen, jobs: int
) -> int:
    if isinstance(check.run, PerDefinition):
        lines = sum(definition.lines() for definition in chosen.definitions)
        return scaled_budget(lines, jobs=jobs)
    return budget_of(state.lasted.get(check.name), ceiling=session.host.ceiling)


def rekeyed(session: Session, *, state: State, claiming: Claiming) -> State:
    match claiming.keying, state.library:
        case Covered(), Opened() as library:
            batch = keyed(
                claims(session, library=library, claiming=claiming),
                keys=library.keys,
            )
            found = by_check(batch, claimings=(claiming,))
            return replace(state, units=state.units | found)
        case _:
            return state


def checked(state: State, check: Check, *, session: Session) -> State:
    project = state.project
    claiming = claiming_of(
        check,
        language=project.language,
        root=repository_root(session),
        home=Path(session.run.home),
    )
    current = rekeyed(session, state=state, claiming=claiming)
    planned = planned_check(
        session.run.selection,
        project=project,
        passes=passes_of(session, state=current, check=claiming.check),
        check=check,
    )
    told = reported(session, state=current, results=planned.results)
    scopes = running(planned.scopes)
    if not scopes:
        return told
    slots = pool.slots(session.run.environment)
    claim = pool.granted(slots, owned=1) if check.parallel else nullcontext(1)
    with claim as jobs:
        return reduce(
            partial(
                batch_checked,
                session=session,
                batching=Batching(check=check, claiming=claiming, jobs=jobs),
            ),
            batches_of(
                check,
                state=told,
                scopes=scopes,
                room=batch_room(session.host.ceiling, jobs=jobs),
            ),
            told,
        )


def batch_checked(
    state: State,
    scopes: Sequence[Scoped],
    *,
    session: Session,
    batching: Batching,
) -> State:
    check, jobs = batching.check, batching.jobs
    context = replace(state.project.context, jobs=jobs)
    chosen = chosen_of(check, state=state, scopes=scopes)
    ran = budgeted(
        session,
        budget=budget_for(
            session, state=state, check=check, chosen=chosen, jobs=jobs
        ),
        measure=check.measure,
        log=log_of(context, name=check.name),
        attempt=partial(
            executed, session.host, context=context, check=check, chosen=chosen
        ),
    )
    reached = Reached(
        name=check.name,
        claiming=batching.claiming,
        scopes=FrozenList(scopes),
        result=LanguageCheckResult,
    )
    return concluded(session, state=state, reached=reached, ran=ran)


def batches_of(
    check: Check, *, state: State, scopes: Sequence[Scoped], room: int
) -> FrozenList[FrozenList[Scoped]]:
    match check.run, state.library:
        case PerDefinition(), Opened(part=part):
            return batched(
                FrozenList(
                    (
                        scoped,
                        sum(
                            each.lines()
                            for each in definitions_in(
                                subjects_in((scoped,)), part=part
                            )
                        ),
                    )
                    for scoped in scopes
                ),
                room=room,
            )
        case _:
            return FrozenList((FrozenList(scopes),))


def command_checked(
    state: State, check: CommandCheck, *, session: Session
) -> State:
    project = state.project
    claiming = command_claiming(check, language=project.language)
    planned = planned_command_check(
        session.run.selection,
        project=project,
        passes=passes_of(session, state=state, check=claiming.check),
        check=check,
    )
    told = reported(session, state=state, results=planned.results)
    scopes = running(planned.scopes)
    if not scopes:
        return told
    command = pinned_command(session.host, context=project.context, check=check)
    ran = budgeted(
        session,
        budget=budget_of(
            told.lasted.get(check.name), ceiling=session.host.ceiling
        ),
        log=log_of(project.context, name=check.name),
        attempt=partial(
            commanded,
            session.host,
            context=project.context,
            name=check.name,
            command=command,
        ),
    )
    reached = Reached(
        name=check.name,
        claiming=claiming,
        scopes=scopes,
        result=CommandCheckResult,
    )
    return concluded(session, state=told, reached=reached, ran=ran)


def through(session: Session, *, state: State) -> State:
    checks = chosen_checks(
        session.run.selection, checks=session.declared.checks
    )
    after_checks = reduce(partial(checked, session=session), checks, state)
    command_checks = after_checks.project.command_checks.entries
    return reduce(
        partial(command_checked, session=session),
        chosen_command_checks(
            session.run.selection, command_checks=command_checks
        ),
        after_checks,
    )


def complained(
    tell: Callable[[str], object], *, failed: Failure | None, prefix: str = ""
) -> None:
    if failed is None:
        return
    _ = tell(f"{prefix}{failed.operation} failed: {failed.diagnostic}\n")


def unshared(repo: Repository, *, remote: Remote) -> int:
    failed = notes.recordings_shared(repo, environment=remote.environment)
    complained(remote.tell, failed=failed, prefix=f"{UNSTORED}: ")
    return 2 if failed is not None else 0


def unstored(repo: Repository, *, remote: Remote) -> int:
    if not notes.unpushed(repo):
        return 0
    failed = notes.push(
        repo, environment=remote.environment, tools=remote.tools
    )
    if failed is None:
        return 0
    complained(remote.tell, failed=failed, prefix=f"{UNSTORED}: ")
    for key in notes.unpushed(repo):
        _ = remote.tell(f"{UNSTORED}: {key} {notes.described(repo, key=key)}\n")
    return 2


class Conclude(Protocol):
    def __call__(self, *, unfetched: Failure | None) -> int: ...


def synced(remote: Remote, *, launch: Conclude) -> int:
    found = repository(remote.folder)
    if isinstance(found, Err):
        return launch(unfetched=None)
    repo = found.value
    fetched = notes.fetch(
        repo, environment=remote.environment, absent_ok=True, tools=remote.tools
    )
    failed = (
        fetched
        if fetched is not None
        else notes.recordings_fetched(repo, environment=remote.environment)
    )
    complained(remote.tell, failed=failed)
    status = launch(unfetched=failed)
    if remote.mode != "run":
        return status
    return max(
        status, unshared(repo, remote=remote), unstored(repo, remote=remote)
    )


def unread(found: Lookup, *, run: Run) -> FrozenList[str]:
    if run.selection.mode != "verify":
        return FrozenList()
    return FrozenList(
        message
        for missing, message in (
            (not found.fetched, UNFETCHED),
            (found.keys is None, UNREAD),
        )
        if missing
    )


def finished(session: Session, *, state: State) -> int:
    status = run_status(state.statuses, errors=state.errors)
    emit(
        session.host.write,
        record=RunResult(
            status=status,
            errors=FrozenList(state.errors),
            logs=session.run.logs,
        ),
    )
    return exit_code(status)


def surveyed(session: Session, *, state: State) -> Plan:
    if state.errors:
        return Plan(errors=state.errors)
    return plan(
        session.run.selection,
        project=state.project,
        checks=session.declared.checks,
        passes=FrozenOrderedDict(
            (check, passes)
            for check in state.units
            if (passes := passes_of(session, state=state, check=check))
            is not None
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
        session, state=reported(session, state=checked, results=results)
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
    started: Run, *, repo: Result[Repository, GitFailure]
) -> Opened | NoLibrarian | str:
    project = Path(started.project)
    match repo:
        case Ok(found):
            match opened(project, root=Path(top(found))):
                case Opened() | NoLibrarian() as library:
                    return library
                case failed:
                    return unopened(started.project, failed=failed)
        case _:
            return NoLibrarian(project=project)


def initial(
    session: Session, *, project: Project, errors: Sequence[str]
) -> State:
    started = session.run
    mode = started.selection.mode
    lasted = durations.remembered(session.durations)
    unkeyed: FrozenOrderedDict[str, FrozenList[Keyed[Subject, Key]]] = (
        FrozenOrderedDict()
    )
    match library_of(started, repo=session.repo):
        case Opened() as library:
            claimings = claimings_of(session, project=project)
            untracked = FrozenOrderedDict(
                (
                    claiming.check,
                    untracked_named(
                        claiming.keying,
                        check=claiming.check,
                        tree=library.keys.tree,
                        part=library.part,
                    ),
                )
                for claiming in claimings
            )
            kept = FrozenList(
                claiming
                for claiming in claimings
                if not untracked.get(claiming.check)
            )
            owned = owned_claims(session, library=library, claimings=kept)
            batch = keyed(
                FrozenList(each.claim for each in owned), keys=library.keys
            )
            units = by_check(batch, claimings=kept)
            overreach = overreach_of(session, owned=owned, library=library)
            return State(
                project=project,
                library=library,
                units=units,
                errors=FrozenList((
                    *errors,
                    *(line for lines in untracked.values() for line in lines),
                    *batch.unknown,
                    *overreach,
                )),
                lasted=lasted,
            )
        case NoLibrarian() if mode == "run":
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


def run(started: Run, *, host: Host, unfetched: Failure | None = None) -> int:
    repo = repository(started.project)
    found = (
        Lookup(keys=notes.lookup(repo.value), fetched=unfetched is None)
        if isinstance(repo, Ok)
        else Lookup(keys=None)
    )
    context = context_of(started)
    session = Session(
        run=started,
        host=host,
        declared=declared(started, context=context),
        repo=repo,
        recorded=FrozenOrderedSet(found.keys or ()),
        durations=durations.location(repo, run=started),
    )
    state = initial(
        session,
        project=project_of(started, context=context),
        errors=unread(found, run=started),
    )
    if started.selection.mode == "run":
        return finished(session, state=carried(session, state=state))
    return verified(session, state=state)
