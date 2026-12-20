from hashlib import sha256
from pathlib import Path, PurePosixPath
from re import fullmatch
from typing import Final, final
lazy from collections.abc import Callable

import pygit2
import std.files
from librarian.core.digests import TreeId
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.core.outcomes import Observed, Passed
from librarian.shell.infrastructure.notes import OUTCOME_SCOPE, outcomes_at
from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    plan_is_attested,
    plan_json,
    read_plan,
)
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, raised
from std.runtime import run

from checks.runtime import receipts
from checks.runtime.git import repository
from checks.runtime.merge_group_outcomes.program import (
    MAIN,
    SHA,
    ResolutionError,
    decode,
    output,
    workflow_value,
)
from checks.runtime.queue_evidence import (
    Evidence,
    artifact_name,
    expected,
    rendered,
    run_name,
)

WORKFLOW: Final = PurePosixPath(".github/workflows/standards.yml")
type Fetch = Callable[[str], str]


@final
@record(unknown="ignore")
class Project:
    full_name: str


@final
@record(unknown="ignore")
class HeadCommit:
    id: Commit
    tree_id: TreeId


@final
@record(unknown="ignore")
class Run:
    id: int
    run_attempt: int
    path: PurePosixPath
    head_sha: Commit
    head_branch: str
    head_commit: HeadCommit
    repository: Project
    head_repository: Project
    event: str
    status: str
    conclusion: str


@final
@record(unknown="ignore")
class Runs:
    total_count: int
    workflow_runs: FrozenList[Run]


@final
@record(unknown="ignore")
class Artifact:
    id: int
    name: str
    size_in_bytes: int
    digest: str


@final
@record(unknown="ignore")
class Artifacts:
    total_count: int
    artifacts: FrozenList[Artifact]


def successful(found: Run) -> bool:
    return (
        found.path == WORKFLOW
        and found.status == "completed"
        and found.conclusion == "success"
        and found.event == "merge_group"
    )


def verified_run(
    runs: Runs,
    *,
    repository: str,
    head: HeadCommit,
) -> Run:
    if runs.total_count != 1:
        raise ResolutionError(message="the successful queue run must be unique")
    match runs.workflow_runs:
        case [found] if (
            found.id > 0
            and found.run_attempt > 0
            and found.head_sha == head.id
            and found.head_commit == head
            and found.repository.full_name == repository
            and found.head_repository == found.repository
            and successful(found)
            and fullmatch(
                rf"gh-readonly-queue/main/pr-[1-9][0-9]*-{SHA}",
                found.head_branch,
            )
        ):
            return found
        case _:
            raise ResolutionError(
                message="expected one successful merge-group run for the main commit and tree"
            )


def artifact(
    files: Artifacts,
    *,
    name: str,
    limit: int,
) -> Artifact:
    match files.artifacts:
        case [item] if (
            files.total_count == 1
            and item.id > 0
            and item.name == name
            and 0 < item.size_in_bytes <= limit
        ):
            return item
        case _:
            raise ResolutionError(
                message="expected a single bounded queue receipt for the successful attempt"
            )


@final
@record
class Download:
    run: str
    text: str


def download(
    head: HeadCommit,
    *,
    repository: str,
    limit: int,
    fetch: Fetch,
) -> Download:
    base = f"repos/{repository}/actions"
    runs = decode(
        fetch(
            f"{base}/workflows/standards.yml/runs?event=merge_group&status=success&head_sha={head.id}"
        ),
        Runs,
    )
    run = verified_run(runs, repository=repository, head=head)
    name = artifact_name(head.tree_id, attempt=run.run_attempt)
    files = decode(
        fetch(f"{base}/runs/{run.id}/artifacts?name={name}"), Artifacts
    )
    item = artifact(files, name=name, limit=limit)
    text = fetch(f"{base}/artifacts/{item.id}/zip")
    contents = text.encode()
    if (
        len(contents) != item.size_in_bytes
        or f"sha256:{sha256(contents).hexdigest()}" != item.digest
    ):
        raise ResolutionError(
            message="the queue receipt does not match the GitHub artifact digest"
        )
    return Download(run=run_name(run.id, attempt=run.run_attempt), text=text)


def accepted(
    text: str,
    *,
    verification: OutcomePlan,
    receipt: receipts.Receipt,
) -> Evidence:
    passes = decode(text, Evidence)
    if (
        passes.receipt != receipt
        or receipt.checkout.commit != verification.commit
        or rendered(passes) != text
        or passes.keys != FrozenList(sorted(FrozenOrderedSet(passes.keys)))
        or not FrozenOrderedSet(passes.keys)
        <= FrozenOrderedSet(verification.keys)
    ):
        raise ResolutionError(
            message="the queue receipt must match the successful run, landed tree and planned checks"
        )
    return passes


def stage(
    repo: pygit2.Repository,
    *,
    plan: Path,
    verified: Path,
    repository: str,
    fetch: Fetch,
) -> receipts.Receipt:
    main = read_plan(plan)
    verification = read_plan(verified)
    head = repo.head.peel(pygit2.Commit)
    if (
        str(head.id) != main.commit
        or verification.commit != main.commit
        or not plan_is_attested(repo, main)
        or not FrozenOrderedSet(verification.keys)
        <= FrozenOrderedSet(main.keys)
    ):
        raise ResolutionError(
            message="the trusted retention plan must match the checked-out main revision"
        )
    tree = str(head.tree_id)
    fresh = receipts.read(expected(verified))
    source = download(
        HeadCommit(id=Commit(main.commit), tree_id=TreeId(tree)),
        repository=repository,
        limit=len(plan_json(verification).encode()) + len(fresh.encode()) + 512,
        fetch=fetch,
    )
    receipt = receipts.Receipt(
        run=source.run,
        checkout=receipts.Checkout(commit=main.commit, tree=tree, index=tree),
        executions=decode(fresh, FrozenList[str]),
    )
    passes = accepted(source.text, verification=verification, receipt=receipt)
    if not passes.keys:
        return receipt
    observations = outcomes_at(
        repo, environment=FrozenOrderedDict.of({OUTCOME_SCOPE: "main"})
    )
    passed = Observed(outcome=Passed(), commit=Commit(main.commit))
    observations.put(
        FrozenOrderedDict((Key(key), passed) for key in passes.keys)
    )
    return receipt


def api(endpoint: str) -> str:
    return output("gh", "api", endpoint)


def import_passes(plan: Path, *, verified: Path, revision: str) -> None:
    if (
        workflow_value("GITHUB_EVENT_NAME") != "push"
        or workflow_value("GITHUB_REF") != MAIN
        or workflow_value("GITHUB_SHA") != revision
    ):
        raise ResolutionError(
            message="only a push of the checked-out revision to main can import queue evidence"
        )
    match repository(Path.cwd()):
        case Err(error):
            raise ResolutionError(message=error.message)
        case opened:
            repo = opened.value
    receipt = stage(
        repo,
        plan=plan,
        verified=verified,
        repository=workflow_value("GITHUB_REPOSITORY"),
        fetch=api,
    )
    target = Path(workflow_value("GITHUB_OUTPUT"))
    text = f"receipt={receipts.rendered(receipt)}\n"
    raised(run(text >> std.files.write(str, mode="append") >> target))
