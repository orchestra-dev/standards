from hashlib import sha256
from pathlib import Path, PurePosixPath
from re import fullmatch, search
from sys import stderr
from typing import Final, final
lazy from collections.abc import Callable

import pygit2
import std.files
from librarian.core import outcomes
from librarian.core.digests import TreeId
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.core.outcomes import Observed, Passed
from librarian.core.receipts import Checkout, Receipt
from librarian.shell.outcome_plan import (
    OutcomePlan,
    plan_is_attested,
    plan_json,
    read_plan,
)
from librarian.shell.outcome_scope import OUTCOME_SCOPE
from librarian.shell.results import outcomes_at
from std.capabilities import retry
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.command import Argv, executed
from std.record import record
from std.result import Err, Ok, Result, raised
from std.runtime import run
from std.schedule import Exponential, take
lazy from std.command import Exited
lazy from std.effect import Effect

from checks.plan.queue import MAIN, SHA, ResolutionError
from checks.plan.receipts import (
    Evidence,
    Expected,
    artifact_name,
    evidence_text,
    expected,
    run_name,
)
from checks.runtime import receipts
from checks.runtime.git import repository
from checks.runtime.merge_group_outcomes.program import (
    decode,
    workflow_value,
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


def eligible(
    exported: Evidence,
    *,
    verification: OutcomePlan,
    planned: Expected,
) -> bool:
    keys = FrozenOrderedSet.of(exported.passes)
    audited = FrozenOrderedSet.of(planned.audited)
    supplied = FrozenOrderedSet.of(
        key
        for key, evidence in exported.passes.items()
        if evidence is outcomes.Evidence.PYTEST_READS
    )
    available = FrozenOrderedSet.of(verification.keys)
    return (
        FrozenList.of(exported.passes) == FrozenList.of(sorted(keys))
        and audited <= available
        and supplied == keys & audited
        and keys <= available
    )


def accepted(
    text: str,
    *,
    verification: OutcomePlan,
    receipt: Receipt,
    planned: Expected,
) -> Evidence:
    exported = decode(text, Evidence)
    if not receipt.coverage.valid() or receipt.coverage != planned.coverage:
        raise ResolutionError(
            message="the queue receipt covers a different set of checks"
        )
    if (
        exported.receipt != receipt
        or receipt.checkout.commit != verification.commit
        or raised(evidence_text(exported)) != text
        or not eligible(exported, verification=verification, planned=planned)
    ):
        raise ResolutionError(
            message="the queue receipt must match the successful run, landed tree and planned checks"
        )
    return exported


def stage(
    repo: pygit2.Repository,
    *,
    plan: Path,
    verified: Path,
    repository: str,
    fetch: Fetch,
) -> Receipt:
    main = read_plan(plan)
    verification = read_plan(verified)
    head = repo.head.peel(pygit2.Commit)
    if (
        str(head.id) != main.commit
        or verification.commit != main.commit
        or not plan_is_attested(repo, main)
        or not FrozenOrderedSet.of(verification.keys)
        <= FrozenOrderedSet.of(main.keys)
    ):
        raise ResolutionError(
            message="the trusted retention plan must match the checked-out main revision"
        )
    tree = str(head.tree_id)
    fresh = receipts.read(expected(verified))
    planned = decode(fresh, Expected)
    source = download(
        HeadCommit(id=Commit(main.commit), tree_id=TreeId(tree)),
        repository=repository,
        limit=2 * len(plan_json(verification).encode())
        + len(fresh.encode())
        + 512,
        fetch=fetch,
    )
    receipt = Receipt(
        run=source.run,
        checkout=Checkout(commit=main.commit, tree=tree, index=tree),
        coverage=planned.coverage,
    )
    evidence = accepted(
        source.text, verification=verification, receipt=receipt, planned=planned
    )
    if not evidence.passes:
        return receipt
    observations = outcomes_at(
        repo, environment=FrozenOrderedDict.of({OUTCOME_SCOPE: "main"})
    )
    observations.put(
        FrozenOrderedDict.of_pairs(
            (
                Key(key),
                Observed(
                    outcome=Passed(), commit=Commit(main.commit), evidence=proof
                ),
            )
            for key, proof in evidence.passes.items()
        )
    )
    return receipt


@final
@record
class ReadFailure:
    code: str

    @property
    def message(self) -> str:
        return f"GitHub queue evidence read failed after three attempts ({self.code})"


def response(done: Exited) -> Result[str, ReadFailure | ResolutionError]:
    if done.status == 0:
        return Ok(done.stdout.decode())
    detail = done.stderr.decode(errors="replace")
    status = search(r"\bHTTP ([1-5][0-9]{2})\b", detail)
    code = status.group() if status else f"exit {done.status}"
    if done.status == 1 and (
        status is None
        or code.startswith("HTTP 5")
        or code in {"HTTP 408", "HTTP 429"}
    ):
        return Err(ReadFailure(code=code))
    return Err(
        ResolutionError(message=f"GitHub queue evidence read refused ({code})")
    )


def request[R](
    fetch: Effect[Exited, OSError, R],
) -> Effect[str, OSError | ReadFailure | ResolutionError, R]:
    pauses = Exponential(seconds=1) >> take(2)
    return retry(on=ReadFailure)[pauses](fetch >> response)


def api(endpoint: str) -> str:
    fetch = Argv.of("gh", "api", endpoint) >> executed
    match request(fetch) > run:
        case Ok(text):
            return text
        case failure:
            problem = failure.error
    match problem:
        case OSError():
            raise problem
        case _:
            _ = stderr.write(f"{problem.message}\n")
            raise ResolutionError(message=problem.message)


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
    raised(text >> std.files.write(str, mode="append") >> target > run)
