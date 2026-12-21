from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pygit2
import pytest
from librarian.core.digests import TreeId
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.core.outcomes import Observed, Passed
from librarian.shell.infrastructure.notes import OUTCOME_SCOPE, outcomes_at
from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    attest_plan,
    plan_json,
)
from standards_testkit.shells import committed
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict
from std.command import Exited
from std.effect import settled
from std.result import Err, Ok, raised
from std.runtime import TestClock, run
lazy from std.collections import OrderedSequence
lazy from std.effect import Effect

from checks.plan import receipts
from checks.plan.queue import ResolutionError
from checks.runtime.reconcile_outcomes import queue


def answer(status: int, *, problem: bytes = b"") -> Exited:
    return Exited(
        argv=FrozenList(("gh", "api", "workflows")),
        status=status,
        stdout=b"complete" if not status else b"partial response",
        stderr=problem,
    )


def fetched(replies: Iterator[Exited]) -> Effect[Exited]:
    return settled(Ok(replies)) >> next


@pytest.mark.parametrize("status", FrozenList((408, 429, 503)))
def test_an_interrupted_read_retries_only_the_request(status: int) -> None:
    replies = iter((
        answer(1, problem=f"gh: Unavailable (HTTP {status})".encode()),
        answer(1, problem=b"read timeout"),
        answer(0),
    ))
    clock = TestClock()
    start = clock.now()
    work = queue.request(fetched(replies))
    assert run(work, clock=clock) == Ok("complete")
    assert clock.now() - start == timedelta(seconds=3)


@pytest.mark.parametrize(
    ("status", "problem", "reason"),
    FrozenList((
        (1, b"gh: Forbidden (HTTP 403)", "HTTP 403"),
        (1, b"gh: Unknown artifact (HTTP 404)", "HTTP 404"),
        (4, b"authentication required", "exit 4"),
    )),
)
def test_permanent_failure_cannot_expose_partial_evidence_or_diagnostics(
    status: int,
    problem: bytes,
    reason: str,
) -> None:
    replies = iter((answer(status, problem=problem + b" private detail"),))
    work = queue.request(fetched(replies))
    result = run(work, clock=TestClock())
    assert isinstance(result, Err)
    assert isinstance(result.error, ResolutionError)
    assert reason in result.error.message
    assert "private detail" not in result.error.message


def test_missing_cli_fails_without_a_retry() -> None:
    clock = TestClock()
    start = clock.now()
    error = FileNotFoundError("missing gh")
    failed: Effect[Exited, OSError] = settled(Err(error))
    assert run(queue.request(failed), clock=clock) == Err(error)
    assert clock.now() == start


def test_github_read_fails_after_three_attempts() -> None:
    replies = iter((answer(1, problem=b"gh: Unavailable (HTTP 502)"),) * 3)
    work = queue.request(fetched(replies))
    result = run(work, clock=TestClock())
    assert isinstance(result, Err)
    assert isinstance(result.error, queue.ReadFailure)
    assert "HTTP 502" in result.error.message


def canonical(evidence: receipts.Evidence) -> str:
    return raised(receipts.evidence_text(evidence))


PROJECT: Final = "owner/project"


HEAD: Final = queue.HeadCommit(id=Commit("a" * 40), tree_id=TreeId("b" * 40))


PACKAGE: Final = queue.Project(full_name=PROJECT)


RUN: Final = queue.Run(
    id=91,
    run_attempt=2,
    path=PurePosixPath(".github/workflows/standards.yml"),
    head_sha=HEAD.id,
    head_branch=f"gh-readonly-queue/main/pr-17-{'1' * 40}",
    head_commit=HEAD,
    repository=PACKAGE,
    head_repository=PACKAGE,
    event="merge_group",
    status="completed",
    conclusion="success",
)


KEY: Final = Key("c" * 64)


PLAN: Final = OutcomePlan(commit=HEAD.id, keys=FrozenList((KEY,)))


def responses(head: queue.HeadCommit, *, text: str) -> queue.Fetch:
    base = f"repos/{PROJECT}/actions"
    name = f"queue-{head.tree_id}-2.json"
    source = f'{{"full_name":"{PROJECT}"}}'
    hosts = FrozenOrderedDict.of({
        f"{base}/workflows/standards.yml/runs?event=merge_group&status=success&head_sha={head.id}": (
            '{"total_count":1,"workflow_runs":[{"id":91,"run_attempt":2,'
            '"path":".github/workflows/standards.yml","status":"completed",'
            '"event":"merge_group","conclusion":"success",'
            f'"head_branch":"{RUN.head_branch}","head_sha":"{head.id}",'
            f'"head_commit":{{"id":"{head.id}","tree_id":"{head.tree_id}"}},'
            f'"repository":{source},"head_repository":{source}'
            "}]}"
        ),
        f"{base}/runs/91/artifacts?name={name}": (
            '{"total_count":1,"artifacts":[{"id":75,'
            f'"name":"{name}","size_in_bytes":{len(text.encode())},'
            f'"digest":"sha256:{sha256(text.encode()).hexdigest()}"'
            "}]}"
        ),
        f"{base}/artifacts/75/zip": text,
    })

    def fetch(endpoint: str) -> str:
        payload = hosts.get(endpoint)
        assert payload is not None
        return payload

    return fetch


@pytest.mark.parametrize(
    "candidate",
    FrozenList((
        replace(RUN, head_repository=queue.Project(full_name="fork/project")),
        replace(RUN, repository=queue.Project(full_name="other/project")),
        replace(RUN, run_attempt=0),
        replace(RUN, status="in_progress"),
        replace(RUN, conclusion="failure"),
        replace(RUN, event="pull_request"),
        replace(RUN, path=PurePosixPath(".github/workflows/other.yml")),
        replace(RUN, head_sha=Commit("1" * 40)),
        replace(RUN, head_commit=replace(HEAD, tree_id=TreeId("2" * 40))),
        replace(RUN, head_commit=replace(HEAD, id=Commit("3" * 40))),
        replace(RUN, head_branch=f"gh-readonly-queue/release/pr-17-{'1' * 40}"),
    )),
)
def test_only_this_repositorys_successful_queue_run_can_supply_keys(
    candidate: queue.Run,
) -> None:
    runs = queue.Runs(total_count=1, workflow_runs=FrozenList((candidate,)))
    with pytest.raises(ResolutionError):
        _ = queue.verified_run(runs, repository=PROJECT, head=HEAD)


@pytest.mark.parametrize("count", FrozenList((0, 2)))
def test_queue_run_must_be_unique(count: int) -> None:
    runs = queue.Runs(
        total_count=count, workflow_runs=FrozenList((RUN,) * count)
    )
    with pytest.raises(ResolutionError):
        _ = queue.verified_run(runs, repository=PROJECT, head=HEAD)


@pytest.mark.parametrize(
    ("field", "replacement"),
    FrozenList((
        ("-2.json", "-1.json"),
        ('"total_count":1,"artifacts"', '"total_count":2,"artifacts"'),
        ('"size_in_bytes":', '"size_in_bytes":99'),
        ("sha256:", "sha256:ff"),
        (KEY, "a" * 64),
    )),
)
def test_receipt_must_match_the_attempt_size_and_digest(
    field: str,
    replacement: str,
) -> None:
    text = plan_json(PLAN)
    fetch = responses(HEAD, text=text)

    def altered(endpoint: str) -> str:
        return fetch(endpoint).replace(field, replacement)

    limit = len(text.encode())
    with pytest.raises(ResolutionError):
        _ = queue.download(HEAD, repository=PROJECT, fetch=altered, limit=limit)


PROOF: Final = receipts.Receipt(
    run="github-91-2",
    checkout=receipts.Checkout(
        commit=HEAD.id, tree=HEAD.tree_id, index=HEAD.tree_id
    ),
    executions=FrozenList(("d" * 64,)),
)


VALID: Final = receipts.Evidence(receipt=PROOF, keys=PLAN.keys)


def changed_receipts() -> FrozenList[receipts.Receipt]:
    wrong_commit = replace(PROOF.checkout, commit="f" * 40)
    wrong_tree = replace(PROOF.checkout, tree="a" * 40)
    return FrozenList((
        replace(PROOF, checkout=wrong_commit),
        replace(PROOF, checkout=wrong_tree),
        replace(PROOF, run="github-90-2"),
        replace(PROOF, run="github-91-1"),
        replace(PROOF, executions=FrozenList()),
        replace(PROOF, executions=FrozenList(("e" * 64,))),
    ))


def rejected_evidence() -> Iterator[receipts.Evidence]:
    for receipt in changed_receipts():
        yield replace(VALID, receipt=receipt)
    yield replace(VALID, keys=FrozenList(("d" * 64,)))
    yield replace(VALID, keys=FrozenList((KEY, KEY)))


@pytest.mark.parametrize(
    "text",
    FrozenList((
        *(canonical(evidence) for evidence in rejected_evidence()),
        canonical(VALID).strip(),
        plan_json(PLAN),
        "{}",
    )),
)
def test_only_canonical_verified_keys_at_the_landed_revision_are_accepted(
    text: str,
) -> None:
    with pytest.raises(ResolutionError):
        _ = queue.accepted(text, verification=PLAN, receipt=PROOF)


def write_plan(
    plan: Path,
    *,
    verified: Path,
    main: OutcomePlan,
    expected: receipts.Receipt,
) -> None:
    _ = plan.write_text(plan_json(main), encoding="utf-8")
    _ = verified.write_text(plan_json(main), encoding="utf-8")
    executions = raised(Json(FrozenList[str]).render(expected.executions))
    _ = receipts.expected(verified).write_text(executions, encoding="utf-8")


@pytest.mark.parametrize(
    "keys", FrozenList((FrozenList((KEY,)), FrozenList[Key]()))
)
def test_retention_stages_only_eligible_passes_and_returns_the_fresh_receipt(
    tmp_path: Path,
    keys: OrderedSequence[Key],
) -> None:
    project = tmp_path / "main"
    revision = committed(
        project, files=FrozenOrderedDict.of({"source": "landed"})
    )
    repo = pygit2.Repository(project)
    tree = str(repo.head.peel(pygit2.Commit).tree_id)
    head = queue.HeadCommit(id=Commit(revision), tree_id=TreeId(tree))
    expected = replace(
        PROOF,
        checkout=receipts.Checkout(commit=revision, tree=tree, index=tree),
    )
    plan, verified = tmp_path / "main.json", tmp_path / "verified.json"
    main = replace(PLAN, commit=revision)
    write_plan(plan, verified=verified, main=main, expected=expected)
    evidence = receipts.Evidence(receipt=expected, keys=FrozenList(keys))
    fetch = responses(head, text=canonical(evidence))
    with pytest.raises(ResolutionError) as failure:
        _ = queue.stage(
            repo, plan=plan, verified=verified, repository=PROJECT, fetch=fetch
        )
    assert "trusted retention plan" in failure.value.message
    attest_plan(repo, main)
    assert (
        queue.stage(
            repo, plan=plan, verified=verified, repository=PROJECT, fetch=fetch
        )
        == expected
    )
    observations = outcomes_at(
        repo, environment=FrozenOrderedDict.of({OUTCOME_SCOPE: "main"})
    )
    value = (
        Observed(outcome=Passed(), commit=Commit(revision)) if keys else None
    )
    assert observations.noted((KEY,)).get(KEY) == value
