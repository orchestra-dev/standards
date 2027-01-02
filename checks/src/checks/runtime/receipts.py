from pathlib import Path
from typing import assert_never
lazy from collections.abc import Iterable, Iterator

import librarian.core.receipts
import std.files
from librarian.core.receipts import (
    Checkout,
    Coverage,
    Receipt,
    Refused,
    Started,
    Step,
)
from librarian.shell.execution import Runs
from pygit2 import GitError
from std import blocking, runtime
from std.codec import Json, encode
from std.collections import FrozenList
from std.effect import do
from std.result import Ok, catching, raised, value
lazy from std.collections import OrderedSequence
lazy from std.effect import Steps
lazy from std.schema import Malformed

from checks.plan.receipts import CURRENT, IMPORTED, RECEIPT, Expected, expected
from checks.runtime.git import repository, resolved, top, worktree
lazy from checks.plan.host import Shell
lazy from checks.plan.selection import Stage


def rendered(proof: Receipt) -> str:
    return raised(Json(Receipt).render(proof))


def read(path: Path) -> str:
    match path >> std.files.read >> std.files.text > runtime.run(core_limit=1):
        case Ok(text):
            return text
        case _:
            return ""


def steps(
    projects: Iterable[Path],
    *,
    stages: OrderedSequence[Stage],
) -> Iterator[Step]:
    return (
        Step(project=project.as_posix(), stage=stage)
        for project in projects
        for stage in stages
    )


def storage(folder: Path) -> Path | None:
    match repository(folder):
        case Ok(repo) if not repo.is_bare and top(repo) == folder:
            return Path(repo.path)
        case _:
            return None


@catching(OSError, ValueError, GitError)
def checkout(folder: Path) -> Checkout | None:
    match repository(folder), resolved(folder, revision="HEAD"):
        case Ok(repo), str() as commit:
            index = str(repo.index.write_tree())
        case _:
            return None
    match worktree(folder):
        case Ok(snapshot):
            return Checkout(commit=commit, tree=snapshot.tree, index=index)
        case _:
            return None


@blocking.step
def current(folder: Path) -> Checkout | None:
    return value(checkout(folder) | Ok(None))


def runs(shell: Shell) -> Runs | None:
    if folder := storage(shell.folder):
        return Runs(
            current=folder / CURRENT,
            receipt=folder / RECEIPT,
            checkout=shell.folder >> current,
        )
    return None


def write_expected(
    path: Path,
    *,
    coverage: Coverage,
    audited: Iterable[str],
) -> None:
    plan = Expected(
        coverage=coverage,
        audited=FrozenList.of(sorted(audited)),
    )
    publish = plan >> encode(Json(Expected)) >> std.files.File(expected(path))
    _ = raised(publish > runtime.run(core_limit=1))


def projection(folder: Path, *, project: Path) -> Path:
    step = Step(project=project.as_posix(), stage="verify")
    return folder / step.identity()


def matches(
    proof: Receipt,
    *,
    shell: Shell,
    projects: Iterable[Path],
) -> bool:
    if shell.root is None:
        return False
    paths = (
        expected(projection(shell.root.temp, project=project))
        for project in projects
    )
    plans = FrozenList.of(Json(Expected).parse(read(path)) for path in paths)
    return all(
        isinstance(plan, Ok) for plan in plans
    ) and proof.coverage == librarian.core.receipts.coverage(
        plan.value.coverage for plan in plans if isinstance(plan, Ok)
    )


@do
def finished(
    before: Started,
    *,
    shell: Shell,
    projects: Iterable[Path],
    stages: OrderedSequence[Stage],
) -> Steps[int, OSError | Malformed]:
    match runs(shell), shell.root:
        case Runs() as ledger, root if root is not None:
            outcome = yield from ledger.finish(
                before,
                folder=root.temp,
                steps=steps(projects, stages=stages),
            )
        case _:
            outcome = Refused.CHANGED
    match outcome:
        case Receipt():
            return 0
        case Refused.SUPERSEDED:
            message = "superseded by another run in this checkout"
        case Refused.CHANGED:
            message = "checkout changed during execution"
        case Refused.INCOMPLETE:
            message = "incomplete execution evidence"
        case _:
            assert_never(outcome)
    _ = shell.tell(f"checks run: {message}\n")
    return 2


@do
def accepted(shell: Shell) -> Steps[Receipt | None, OSError]:
    env = shell.environment
    ledger = runs(shell)
    if ledger is None or env.get("GITHUB_EVENT_NAME") == "merge_group":
        return None
    if IMPORTED not in env:
        local = yield from ledger.accepted()
        return local
    if (
        env.get("GITHUB_EVENT_NAME") != "push"
        or env.get("GITHUB_REF") != "refs/heads/main"
    ):
        return None
    match Json(Receipt).parse(env.get(IMPORTED, "")):
        case Ok(proof) if proof.checkout.commit == env.get("GITHUB_SHA"):
            remote = yield from ledger.accepted(imported=proof)
            return remote
        case _:
            return None
