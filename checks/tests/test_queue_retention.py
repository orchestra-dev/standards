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
from librarian.core.outcomes import Evidence, Observed, Passed
from librarian.core.receipts import Checkout, Coverage, Receipt
from librarian.shell.outcome_plan import (
    OutcomePlan,
    Revision,
    UnitAddress,
    attest_plan,
    plan_json,
)
from librarian.shell.outcome_scope import OUTCOME_SCOPE
from librarian.shell.results import outcomes_at
from standards_testkit.shells import committed
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict
from std.command import Exited
from std.effect import settled
from std.record import amend, to
from std.result import Err, Ok, raised
from std.runtime import TestClock, run
lazy from std.collections import OrderedSequence
lazy from std.effect import Effect

from checks.plan import receipts
from checks.plan.queue import ResolutionError
from checks.plan.receipts import Expected
from checks.runtime.reconcile_outcomes import queue
from checks.runtime.reconcile_outcomes.queue import HeadCommit, Run


def answer(status: int, *, problem: bytes = b"") -> Exited:
    return Exited(
        argv=FrozenList("gh", "api", "workflows"),
        status=status,
        stdout=b"complete" if not status else b"partial response",
        stderr=problem,
    )


def fetched(replies: Iterator[Exited]) -> Effect[Exited]:
    return settled(Ok(replies)) >> next


@pytest.mark.parametrize("status", FrozenList(408, 429, 503))
def test_an_interrupted_read_retries_only_the_request(status: int) -> None:
    replies = iter((
        answer(1, problem=f"gh: Unavailable (HTTP {status})".encode()),
        answer(1, problem=b"read timeout"),
        answer(0),
    ))
    clock = TestClock()
    start = clock.now()
    work = queue.request(fetched(replies))
    assert (work > run(clock=clock)) == Ok("complete")
    assert clock.now() - start == timedelta(seconds=3)


@pytest.mark.parametrize(
    ("status", "problem", "reason"),
    FrozenList(
        (1, b"gh: Forbidden (HTTP 403)", "HTTP 403"),
        (1, b"gh: Unknown artifact (HTTP 404)", "HTTP 404"),
        (4, b"authentication required", "exit 4"),
    ),
)
def test_permanent_failure_cannot_expose_partial_evidence_or_diagnostics(
    status: int,
    problem: bytes,
    reason: str,
) -> None:
    replies = iter((answer(status, problem=problem + b" private detail"),))
    work = queue.request(fetched(replies))
    result = work > run(clock=TestClock())
    assert isinstance(result, Err)
    assert isinstance(result.error, ResolutionError)
    assert reason in result.error.message
    assert "private detail" not in result.error.message


def test_missing_cli_fails_without_a_retry() -> None:
    clock = TestClock()
    start = clock.now()
    error = FileNotFoundError("missing gh")
    failed: Effect[Exited, OSError] = settled(Err(error))
    assert (queue.request(failed) > run(clock=clock)) == Err(error)
    assert clock.now() == start


def test_github_read_fails_after_three_attempts() -> None:
    replies = iter((answer(1, problem=b"gh: Unavailable (HTTP 502)"),) * 3)
    work = queue.request(fetched(replies))
    result = work > run(clock=TestClock())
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


PLAN: Final = OutcomePlan(
    commit=Revision(HEAD.id), keys=FrozenList(UnitAddress(KEY))
)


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
    FrozenList(
        amend(
            RUN,
            to(
                Run,
                head_repository=queue.Project(full_name="fork/project"),
            ),
        ),
        amend(
            RUN, to(Run, repository=queue.Project(full_name="other/project"))
        ),
        amend(RUN, to(Run, run_attempt=0)),
        amend(RUN, to(Run, status="in_progress")),
        amend(RUN, to(Run, conclusion="failure")),
        amend(RUN, to(Run, event="pull_request")),
        amend(RUN, to(Run, path=PurePosixPath(".github/workflows/other.yml"))),
        amend(RUN, to(Run, head_sha=Commit("1" * 40))),
        amend(
            RUN,
            to(
                Run,
                head_commit=amend(
                    HEAD, to(HeadCommit, tree_id=TreeId("2" * 40))
                ),
            ),
        ),
        amend(
            RUN,
            to(
                Run,
                head_commit=amend(HEAD, to(HeadCommit, id=Commit("3" * 40))),
            ),
        ),
        amend(
            RUN,
            to(
                Run,
                head_branch=f"gh-readonly-queue/release/pr-17-{'1' * 40}",
            ),
        ),
    ),
)
def test_only_this_repositorys_successful_queue_run_can_supply_keys(
    candidate: queue.Run,
) -> None:
    runs = queue.Runs(total_count=1, workflow_runs=FrozenList(candidate))
    with pytest.raises(ResolutionError):
        _ = queue.verified_run(runs, repository=PROJECT, head=HEAD)


@pytest.mark.parametrize("count", FrozenList(0, 2))
def test_queue_run_must_be_unique(count: int) -> None:
    runs = queue.Runs(
        total_count=count, workflow_runs=FrozenList.of((RUN,) * count)
    )
    with pytest.raises(ResolutionError):
        _ = queue.verified_run(runs, repository=PROJECT, head=HEAD)


@pytest.mark.parametrize(
    ("field", "replacement"),
    FrozenList(
        ("-2.json", "-1.json"),
        ('"total_count":1,"artifacts"', '"total_count":2,"artifacts"'),
        ('"size_in_bytes":', '"size_in_bytes":99'),
        ("sha256:", "sha256:ff"),
        (KEY, "a" * 64),
    ),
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


PROOF: Final = Receipt(
    run="github-91-2",
    checkout=Checkout(commit=HEAD.id, tree=HEAD.tree_id, index=HEAD.tree_id),
    coverage=Coverage(
        executions=FrozenList("d" * 64), bindings=FrozenList("a" * 64)
    ),
)


PLANNED: Final = receipts.Expected(
    coverage=PROOF.coverage, audited=FrozenList()
)
VALID: Final = receipts.Evidence(
    receipt=PROOF, passes=FrozenOrderedDict.of({str(KEY): Evidence.UNAUDITED})
)


def changed_receipts() -> FrozenList[Receipt]:
    wrong_commit = amend(PROOF.checkout, to(Checkout, commit="f" * 40))
    wrong_tree = amend(PROOF.checkout, to(Checkout, tree="a" * 40))
    other_checks = amend(
        PROOF.coverage, to(Coverage, executions=FrozenList("e" * 64))
    )
    missing_binding = amend(PROOF.coverage, to(Coverage, bindings=FrozenList()))
    return FrozenList(
        amend(PROOF, to(Receipt, checkout=wrong_commit)),
        amend(PROOF, to(Receipt, checkout=wrong_tree)),
        amend(PROOF, to(Receipt, run="github-90-2")),
        amend(PROOF, to(Receipt, run="github-91-1")),
        amend(PROOF, to(Receipt, coverage=Coverage())),
        amend(PROOF, to(Receipt, coverage=other_checks)),
        amend(PROOF, to(Receipt, coverage=missing_binding)),
    )


def rejected_evidence() -> Iterator[receipts.Evidence]:
    for receipt in changed_receipts():
        yield amend(VALID, to(receipts.Evidence, receipt=receipt))
    yield amend(
        VALID,
        to(
            receipts.Evidence,
            passes=FrozenOrderedDict.of({"d" * 64: Evidence.UNAUDITED}),
        ),
    )
    yield amend(
        VALID,
        to(
            receipts.Evidence,
            passes=FrozenOrderedDict.of({str(KEY): Evidence.PYTEST_READS}),
        ),
    )


@pytest.mark.parametrize(
    "text",
    FrozenList(
        *(canonical(evidence) for evidence in rejected_evidence()),
        canonical(VALID).strip(),
        canonical(VALID).replace(f'"{KEY}":', f'"{KEY}":"unaudited","{KEY}":'),
        plan_json(PLAN),
        "{}",
    ),
)
def test_only_canonical_verified_keys_at_the_landed_revision_are_accepted(
    text: str,
) -> None:
    with pytest.raises(ResolutionError):
        _ = queue.accepted(
            text, verification=PLAN, receipt=PROOF, planned=PLANNED
        )


def test_retention_rejects_a_different_plan_even_with_the_same_fresh_checks() -> (
    None
):
    coverage = amend(PROOF.coverage, to(Coverage, bindings=FrozenList()))
    with pytest.raises(ResolutionError) as failure:
        _ = queue.accepted(
            canonical(VALID),
            verification=PLAN,
            receipt=PROOF,
            planned=amend(PLANNED, to(Expected, coverage=coverage)),
        )
    assert "different set of checks" in failure.value.message


def write_plan(
    plan: Path,
    *,
    verified: Path,
    main: OutcomePlan,
    expected: Receipt,
    audited: OrderedSequence[str],
) -> None:
    _ = plan.write_text(plan_json(main), encoding="utf-8")
    _ = verified.write_text(plan_json(main), encoding="utf-8")
    projection = receipts.Expected(
        coverage=expected.coverage, audited=FrozenList.of(audited)
    )
    executions = raised(Json(receipts.Expected).render(projection))
    _ = receipts.expected(verified).write_text(executions, encoding="utf-8")


@pytest.mark.parametrize(
    "proof", FrozenList(Evidence.UNAUDITED, Evidence.PYTEST_READS, None)
)
def test_retention_stages_only_eligible_passes_and_returns_the_fresh_receipt(
    tmp_path: Path,
    proof: Evidence | None,
) -> None:
    project = tmp_path / "main"
    revision = committed(
        project, files=FrozenOrderedDict.of({"source": "landed"})
    )
    repo = pygit2.Repository(project)
    tree = str(repo.head.peel(pygit2.Commit).tree_id)
    expected = amend(
        PROOF,
        to(
            Receipt,
            checkout=Checkout(commit=revision, tree=tree, index=tree),
        ),
    )
    plan, verified = tmp_path / "main.json", tmp_path / "verified.json"
    main = amend(PLAN, to(OutcomePlan, commit=Revision(revision)))
    audited = main.keys if proof is Evidence.PYTEST_READS else FrozenList[str]()
    write_plan(
        plan, verified=verified, main=main, expected=expected, audited=audited
    )
    passes = (
        FrozenOrderedDict.of({str(KEY): proof})
        if proof is not None
        else FrozenOrderedDict[str, Evidence]()
    )
    evidence = receipts.Evidence(receipt=expected, passes=passes)
    fetch = responses(
        queue.HeadCommit(id=Commit(revision), tree_id=TreeId(tree)),
        text=canonical(evidence),
    )
    with pytest.raises(ResolutionError) as failure:
        _ = queue.stage(
            repo, plan=plan, verified=verified, repository=PROJECT, fetch=fetch
        )
    assert "trusted retention plan" in failure.value.message
    raised(attest_plan(repo, main) > run)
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
        Observed(outcome=Passed(), commit=Commit(revision), evidence=proof)
        if proof is not None
        else None
    )
    assert observations.noted((KEY,)).get(KEY) == value


def test_queue_cannot_strip_a_required_audit() -> None:
    audited = amend(PLANNED, to(Expected, audited=PLAN.keys))
    with pytest.raises(ResolutionError) as failure:
        _ = queue.accepted(
            canonical(VALID), verification=PLAN, receipt=PROOF, planned=audited
        )
    assert "planned checks" in failure.value.message
