from pathlib import Path
from typing import Final
lazy from collections.abc import Iterable, Iterator

import pygit2
import std.files
from librarian.core import outcomes
from librarian.core.keys import Key
from librarian.core.outcomes import Observed, Passed
from librarian.core.receipts import Checkout, Coverage, Receipt, Refused
from librarian.shell.execution import collect
from librarian.shell.outcome_plan import (
    OutcomePlan,
    Revision,
    UnitAddress,
    plan_json,
    read_plan,
)
from librarian.shell.results import private_outcomes
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import collected
from std.result import Err, catching, raised
from std.runtime import run
lazy from librarian.core.receipts import Step
lazy from librarian.shell.results import OutcomeStore
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.effect import Effect

from checks.plan.receipts import (
    Evidence,
    artifact_name,
    evidence_text,
    run_name,
)
from checks.plan.selection import stages_of
from checks.runtime import receipts
from checks.runtime.git import repository
from checks.runtime.outcome_plan import clean_commit
lazy from checks.plan.host import RunRoot, Shell
lazy from checks.runtime.git import Repository

DIRECTORY: Final = "STANDARDS_QUEUE_EVIDENCE"


def write_keys(
    path: Path,
    *,
    commit: str,
    keys: Iterable[str],
) -> Effect[bytes, OSError]:
    unique = FrozenOrderedSet.of(keys)
    ordered = FrozenList.of(UnitAddress(key) for key in sorted(unique))
    plan = OutcomePlan(commit=Revision(commit), keys=ordered)
    return plan_json(plan).encode() >> std.files.New(path)


def part_file(folder: Path, *, step: Step) -> Path:
    return folder / f"written-{step.identity()}.json"


def part_keys(files: Iterable[Path], *, commit: str) -> Iterator[Key]:
    reading = collected(read_plan(file) for file in files)
    plans = raised(reading > run)
    if any(plan.commit != commit for plan in plans):
        message = "a queue part ran at a different commit"
        raise ValueError(message)
    return (Key(key) for plan in plans for key in plan.keys)


def confirmed(
    store: OutcomeStore,
    *,
    commit: str,
    keys: Iterable[Key],
) -> OrderedMapping[str, outcomes.Evidence]:
    seen = store.noted(keys)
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
    return FrozenOrderedDict.of_pairs(
        (key, note.evidence)
        for key in sorted(seen)
        if isinstance(note := seen.get(key), Observed)
    )


def confirmed_parts(
    repo: Repository,
    *,
    root: RunRoot,
    projects: Iterable[Path],
    commit: str,
) -> OrderedMapping[str, outcomes.Evidence]:
    steps = receipts.steps(projects, stages=stages_of("queue"))
    files = (part_file(root.folder, step=step) for step in steps)
    return confirmed(
        private_outcomes(repo, name=root.run),
        commit=commit,
        keys=part_keys(files, commit=commit),
    )


def coverage_of(
    root: RunRoot,
    *,
    parts: OrderedSequence[Path],
) -> Coverage:
    if not parts:
        return Coverage()
    stages = stages_of("queue")
    collecting = collect(
        root.temp,
        run=root.run,
        steps=receipts.steps(parts, stages=stages),
    )
    match raised(collecting > run):
        case Refused():
            message = "incomplete execution evidence for the merge group"
            raise ValueError(message)
        case coverage:
            return coverage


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
    parts = FrozenList.of(projects)
    passed = confirmed_parts(
        repo, root=shell.root, projects=parts, commit=revision
    )
    tree = str(repo.head.peel(pygit2.Commit).tree_id)
    receipt = Receipt(
        run=run_name(identifier, attempt=attempt),
        checkout=Checkout(commit=revision, tree=tree, index=tree),
        coverage=coverage_of(shell.root, parts=parts),
    )
    export = Evidence(receipt=receipt, passes=FrozenOrderedDict.of(passed))
    data = raised(evidence_text(export))
    path = folder / artifact_name(tree, attempt=attempt)
    _ = raised(data >> std.files.New(path) > run)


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
