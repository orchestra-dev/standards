from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import pygit2
import std.files
from librarian.core.digests import content_digest
from librarian.core.keys import Key
from librarian.core.outcomes import Observed, Passed
from librarian.shell.infrastructure.notes import Outcomes
from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    plan_json,
    read_plan,
)
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Err, catching, raised
from std.runtime import run

from checks.runtime import receipts
from checks.runtime.git import repository
from checks.runtime.outcome_plan import clean_commit
lazy from checks.runtime.git import Repository
lazy from checks.runtime.shell import Shell

DIRECTORY: Final = "STANDARDS_QUEUE_EVIDENCE"
LOCAL: Final = "refs/worktree/standards/queue-outcomes"


@final
@record
class Evidence:
    receipt: receipts.Receipt
    keys: FrozenList[str]


def run_name(id_: int, *, attempt: int) -> str:
    return f"github-{id_}-{attempt}"


def rendered(evidence: Evidence) -> str:
    return raised(Json(Evidence).render(evidence)) + "\n"


def expected(path: Path) -> Path:
    return path.with_name(f"{path.name}.executions.json")


def write_expected(path: Path, *, executions: Iterable[str]) -> None:
    text = raised(Json(FrozenList[str]).render(FrozenList(sorted(executions))))
    receipts.saved(expected(path), text=text)


def artifact_name(tree: str, *, attempt: int) -> str:
    return f"queue-{tree}-{attempt}.json"


def write_keys(path: Path, *, commit: str, keys: Iterable[str]) -> None:
    plan = OutcomePlan(
        commit=commit, keys=FrozenList(sorted(FrozenOrderedSet(keys)))
    )
    raised(
        run(
            plan_json(plan).encode()
            >> std.files.write(bytes, mode="exclusive")
            >> path
        )
    )


def part_file(folder: Path, *, project: Path) -> Path:
    return (
        folder / f"written-{content_digest(project.as_posix().encode())}.json"
    )


def part_keys(files: Iterable[Path], *, commit: str) -> Iterator[Key]:
    plans = FrozenList(read_plan(file) for file in files)
    if any(plan.commit != commit for plan in plans):
        message = "a queue part ran at a different commit"
        raise ValueError(message)
    return (Key(key) for plan in plans for key in plan.keys)


def confirmed(
    repo: Repository,
    *,
    commit: str,
    keys: Iterable[Key],
) -> Iterator[str]:
    outcomes = Outcomes(repository=repo, sources=FrozenList((LOCAL,)))
    seen = outcomes.noted(keys)
    for value in seen.values():
        match value:
            case Observed(commit=revision, outcome=Passed()) if (
                revision == commit
            ):
                pass
            case _:
                message = (
                    "a written key has no unambiguous queue pass at this commit"
                )
                raise ValueError(message)
    return iter(seen)


def confirmed_parts(
    repo: Repository,
    *,
    root: Path,
    projects: Iterable[Path],
    commit: str,
) -> Iterator[str]:
    files = (part_file(root, project=project) for project in projects)
    return confirmed(repo, commit=commit, keys=part_keys(files, commit=commit))


@catching(OSError, ValueError, pygit2.GitError)
def exported(shell: Shell, *, folder: Path, projects: Iterable[Path]) -> None:
    revision = shell.environment.get("GITHUB_SHA", "")
    attempt = int(shell.environment.get("GITHUB_RUN_ATTEMPT", "0"))
    identifier = int(shell.environment.get("GITHUB_RUN_ID", "0"))
    match repository(shell.folder):
        case Err(error):
            raise ValueError(error.message)
        case opened:
            repo = opened.value
    if (
        not clean_commit(shell, commit=revision)
        or attempt < 1
        or identifier < 1
        or shell.root is None
    ):
        message = "expected a clean checkout at the merge group commit"
        raise ValueError(message)
    parts = FrozenList(projects)
    passed = confirmed_parts(
        repo, root=shell.root.folder, projects=parts, commit=revision
    )
    tree = str(repo.head.peel(pygit2.Commit).tree_id)
    receipt = receipts.Receipt(
        run=run_name(identifier, attempt=attempt),
        checkout=receipts.Checkout(commit=revision, tree=tree, index=tree),
        executions=receipts.collected(
            shell.root.temp, projects=parts, stages=FrozenList(("all",))
        ),
    )
    data = rendered(Evidence(receipt=receipt, keys=FrozenList(sorted(passed))))
    path = folder / artifact_name(tree, attempt=attempt)
    raised(run(data >> std.files.write(str, mode="exclusive") >> path))


def concluded(shell: Shell, *, status: int, projects: Iterable[Path]) -> int:
    destination = shell.environment.get(DIRECTORY)
    if status or not destination:
        return status
    match exported(shell, folder=Path(destination), projects=projects):
        case Err(error):
            _ = shell.tell(
                f"checks verify: cannot export queue evidence: {error}\n"
            )
            return 2
        case _:
            return 0
