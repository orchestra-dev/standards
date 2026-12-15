from dataclasses import replace
from pathlib import Path
from re import fullmatch
from sys import executable
from tempfile import TemporaryDirectory
from typing import Protocol, final

from librarian.shell.infrastructure.notes import (
    OUTCOME_REVISION,
    OUTCOME_SCOPE,
    outcome_scope,
    staged_tip,
)
from librarian.shell.infrastructure.outcome_notes.plans import plan_json
from librarian.shell.infrastructure.outcome_notes.transport import (
    MAIN_BACKUP,
    MAIN_REF,
    SnapshotRemote,
)
from pygit2 import Oid
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err
lazy from librarian.shell.infrastructure.outcome_notes.plans import OutcomePlan

from checks.plan.declaration import Invocation
from checks.runtime.git import has_remote, repository, resolved
from checks.runtime.merge_group_outcomes import (
    MAIN,
    CommandError,
    ResolutionError,
    open_number,
)
from checks.runtime.notes import ORIGIN
from checks.runtime.outcome_plan import clean_commit
lazy from checks.plan.selection import Mode
lazy from checks.runtime.git import Repository
lazy from checks.runtime.notes import Failure
lazy from checks.runtime.runner import Conclude
lazy from checks.runtime.shell import Shell


@final
@record
class Publication:
    repository: Repository
    commit: str
    number: int | None
    initially_clean: bool


class PlanAt(Protocol):
    def __call__(self, *, commit: str) -> OutcomePlan | None: ...


def inferred_scope(origin: str, *, commit: str) -> str | None:
    github = fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
        origin.removesuffix(".git"),
    )
    if github is None:
        return None
    try:
        number = open_number(commit, repository=github.group(1))
    except (CommandError, OSError, ResolutionError):
        return None
    return f"pr/{number}" if number is not None else None


def scoped_run(shell: Shell, *, mode: Mode) -> tuple[Shell, bool]:
    if mode == "verify" or shell.environment.get(OUTCOME_SCOPE):
        return shell, True
    found = repository(shell.folder)
    if isinstance(found, Err) or not has_remote(found.value, name=ORIGIN):
        return shell, True
    repo = found.value
    origin = repo.remotes[ORIGIN]
    remote = SnapshotRemote(
        repository=repo, remote=ORIGIN, environment=shell.environment
    )
    scope = None
    try:
        refs = remote.refs(
            MAIN,
            MAIN_REF,
            MAIN_BACKUP,
            "refs/notes/librarian-outcomes-pr/*",
            "refs/librarian/outcome-leases/*",
        )
        if not origin.push_url or origin.push_url == origin.url:
            if not any(ref != MAIN for ref in refs):
                return shell, True
            commit = resolved(shell.folder, revision="HEAD")
            if commit is not None and mode == "run":
                scope = (
                    "main"
                    if commit == str(refs.get(MAIN))
                    else inferred_scope(origin.url or "", commit=commit)
                )
    except OSError:
        pass
    if scope is None:
        _ = shell.tell(
            f"checks {mode}: could not identify a publishable outcome scope at origin. Observations remain local.\n"
        )
    scoped = FrozenOrderedDict.of({OUTCOME_SCOPE: scope or "main"})
    return replace(shell, environment=shell.environment | scoped), scope is not None


def publication_at(shell: Shell, *, mode: Mode) -> Publication | None:
    scope = outcome_scope(shell.environment)
    if scope is None or mode != "run":
        return None
    if not scope.writable:
        message = f"{OUTCOME_SCOPE} must be main or pr/<number> for checks run"
        raise ValueError(message)
    repo = repository(shell.folder)
    commit = resolved(shell.folder, revision="HEAD")
    if isinstance(repo, Err) or commit is None:
        return None
    return Publication(
        repository=repo.value,
        commit=commit,
        number=scope.number,
        initially_clean=clean_commit(shell, commit=commit),
    )


def staged_at(shell: Shell, *, publication: Publication) -> Shell:
    revision = FrozenOrderedDict.of({OUTCOME_REVISION: publication.commit})
    return replace(shell, environment=shell.environment | revision)


def publish(shell: Shell, *, plan: OutcomePlan, number: int | None) -> int:
    destination = ("--pr", str(number)) if number is not None else ()
    temporary = shell.root.temp if shell.root is not None else None
    try:
        with TemporaryDirectory(dir=temporary) as folder:
            path = Path(folder, "outcome-plan.json")
            _ = path.write_text(plan_json(plan), encoding="utf-8")
            done = shell.tools.run(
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
                    cwd=shell.folder,
                    env=shell.environment,
                ),
            )
    except OSError:
        _ = shell.tell(
            "librarian notes publish failed: could not write the outcome plan\n"
        )
        return 2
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
    unfetched: Failure | None,
) -> int:
    status = launch(unfetched=unfetched)
    try:
        revision = Oid(hex=found.commit)
    except ValueError:
        _ = shell.tell(
            "checks run: invalid starting revision. Outcomes remain local.\n"
        )
        return max(status, 2)
    if (
        staged_tip(
            found.repository, revision=revision, environment=shell.environment
        )
        is None
    ):
        return status
    if unfetched is not None or not has_remote(found.repository, name=ORIGIN):
        _ = shell.tell(
            "checks run: outcomes remain local because origin outcomes are unavailable\n"
        )
        return status
    if not found.initially_clean or not clean_commit(
        shell, commit=found.commit
    ):
        _ = shell.tell(
            "checks run: publication needs a clean checkout at the starting revision. Outcomes remain local.\n"
        )
        return status
    plan = plan_at(commit=found.commit)
    if plan is None:
        return max(status, 2)
    return max(status, publish(shell, plan=plan, number=found.number))
