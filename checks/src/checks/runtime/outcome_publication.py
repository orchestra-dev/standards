from enum import Enum, auto
from pathlib import Path
from re import fullmatch
from sys import executable
from tempfile import TemporaryDirectory
from typing import Protocol, final

from librarian.shell.outcome_plan import plan_json
from librarian.shell.outcome_scope import (
    OUTCOME_REVISION,
    OUTCOME_SCOPE,
    outcome_scope,
)
from librarian.shell.results import Results, has_staged_outcomes
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, stateful, to
from std.result import Err, Ok, catching, value
lazy from librarian.shell.outcome_plan import OutcomePlan

from checks.plan.declaration import Finished, Invocation
from checks.plan.queue import CommandError, ResolutionError
from checks.runtime import measurements
from checks.runtime.adapters import completed
from checks.runtime.git import has_remote, repository, resolved
from checks.runtime.merge_group_outcomes.program import open_number
from checks.runtime.notes import ORIGIN
from checks.runtime.outcome_plan import clean_commit
lazy from checks.plan.host import NoteFailure, Shell
lazy from checks.plan.selection import Mode
lazy from checks.runtime.git import Repository
lazy from checks.runtime.runner import Conclude


class StartingCheckout(Enum):
    CLEAN = auto()
    DIRTY = auto()


@final
@stateful
class Publication:
    repository: Repository
    commit: str
    number: int | None
    starting_checkout: StartingCheckout


class PlanAt(Protocol):
    def __call__(self, *, commit: str) -> OutcomePlan | None: ...


def inferred_scope(origin: str, *, commit: str) -> str | None:
    github = fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
        origin.removesuffix(".git"),
    )
    if github is None:
        return None
    found = catching(CommandError, OSError, ResolutionError)(open_number)(
        commit, repository=github.group(1)
    )
    number = value(found | Ok(None))
    return f"pr/{number}" if number is not None else None


def scoped_run(shell: Shell, *, mode: Mode) -> tuple[Shell, bool]:
    if shell.environment.get(OUTCOME_SCOPE):
        return shell, True
    match repository(shell.folder):
        case Err():
            return shell, True
        case found:
            repo = found.value
    origin = next((each for each in repo.remotes if each.name == ORIGIN), None)
    if origin is None:
        return shell, True
    if mode != "verify" and origin.push_url and origin.push_url != origin.url:
        return local_run(shell, mode=mode)
    return bounded_run(shell, mode=mode, repo=repo, origin=origin.url or "")


def bounded_run(
    shell: Shell,
    *,
    mode: Mode,
    repo: Repository,
    origin: str,
) -> tuple[Shell, bool]:
    results = Results(
        repository=repo, remote=ORIGIN, environment=shell.environment
    )
    match catching(OSError)(results.publication_state)():
        case Err():
            return local_run(shell, mode=mode)
        case found:
            state = found.value
    if state is None:
        return shell, True
    scope = selected_scope(shell, mode=mode, main=state.main, origin=origin)
    if scope is None:
        return local_run(shell, mode=mode)
    return with_scope(shell, scope=scope), True


def local_run(shell: Shell, *, mode: Mode) -> tuple[Shell, bool]:
    if mode == "verify":
        return with_scope(shell, scope="main"), False
    _ = shell.tell(
        f"checks {mode}: could not identify a publishable outcome scope at origin. Observations remain local.\n"
    )
    return with_scope(shell, scope="main"), False


def with_scope(shell: Shell, *, scope: str) -> Shell:
    scoped = FrozenOrderedDict.of({OUTCOME_SCOPE: scope})
    return amend(shell, to(Shell, environment=shell.environment | scoped))


def selected_scope(
    shell: Shell,
    *,
    mode: Mode,
    main: str | None,
    origin: str,
) -> str | None:
    commit = resolved(shell.folder, revision="HEAD")
    if commit is None or mode == "mutate":
        return None
    return "main" if commit == main else inferred_scope(origin, commit=commit)


@catching(ValueError)
def publication_at(shell: Shell, *, mode: Mode) -> Publication | None:
    scope = outcome_scope(shell.environment)
    if scope is None or mode != "run":
        return None
    if not scope.writable:
        message = f"{OUTCOME_SCOPE} must be main or pr/<number> for checks run"
        raise ValueError(message)
    directory = shell.folder
    repo = repository(directory)
    commit = resolved(directory, revision="HEAD")
    match repo, commit:
        case Ok(found), str():
            return Publication(
                repository=found,
                commit=commit,
                number=scope.number,
                starting_checkout=(
                    StartingCheckout.CLEAN
                    if clean_commit(shell, commit=commit)
                    else StartingCheckout.DIRTY
                ),
            )
        case _:
            return None


def staged_at(shell: Shell, *, publication: Publication) -> Shell:
    revision = FrozenOrderedDict.of({OUTCOME_REVISION: publication.commit})
    return amend(shell, to(Shell, environment=shell.environment | revision))


@catching(OSError)
def publish_plan(
    shell: Shell,
    *,
    plan: OutcomePlan,
    number: int | None,
) -> Finished:
    destination = ("--pr", str(number)) if number is not None else ()
    temporary = shell.root.temp if shell.root is not None else None
    with TemporaryDirectory(dir=temporary) as folder:
        path = Path(folder) / "outcome-plan.json"
        _ = path.write_text(plan_json(plan), encoding="utf-8")
        work = shell.tools.run(
            Invocation(
                argv=FrozenList((
                    executable,
                    "-I",
                    "-m",
                    "librarian",
                    "notes",
                    "publish",
                    str(path),
                    *destination,
                )),
                cwd=shell.folder.as_posix(),
                env=shell.environment,
            ),
        )
        return completed(work)


def publish(shell: Shell, *, plan: OutcomePlan, number: int | None) -> int:
    match publish_plan(shell, plan=plan, number=number):
        case Err():
            _ = shell.tell(
                "librarian notes publish failed: could not write the outcome plan\n"
            )
            return 2
        case found:
            done = found.value
    if done.status:
        _ = shell.tell(
            f"librarian notes publish failed (exit status {done.status}). Observations remain local.\n"
        )
        return 2
    return 0


def publishing(
    found: Publication,
    *,
    shell: Shell,
    launch: Conclude,
    plan_at: PlanAt,
    unfetched: NoteFailure | None,
) -> int:
    status = launch(unfetched=unfetched)
    match catching(ValueError)(has_staged_outcomes)(
        found.repository, revision=found.commit, environment=shell.environment
    ):
        case Err():
            _ = shell.tell(
                "checks run: invalid starting revision. Outcomes remain local.\n"
            )
            return max(status, 2)
        case Ok(value=False):
            return status
        case _:
            pass
    if unfetched is not None or not has_remote(found.repository, name=ORIGIN):
        _ = shell.tell(
            "checks run: outcomes remain local because origin outcomes are unavailable\n"
        )
        return status
    if found.starting_checkout is StartingCheckout.DIRTY or not clean_commit(
        shell, commit=found.commit
    ):
        _ = shell.tell(
            "checks run: publication needs a clean checkout at the starting revision. Outcomes remain local.\n"
        )
        return status
    plan = plan_at(commit=found.commit)
    if plan is None:
        return max(status, 2)
    started = shell.clock()
    published = publish(shell, plan=plan, number=found.number)
    measurements.phase(
        shell,
        mode="run",
        name="publish",
        seconds=shell.clock() - started,
    )
    return max(status, published)
