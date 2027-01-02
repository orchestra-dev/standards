from io import StringIO
from pathlib import Path

import pygit2
import pytest
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.core.outcomes import Observed, Passed
from librarian.core.receipts import Receipt
from librarian.shell.outcome_plan import (
    UnitAddress,
    read_plan,
)
from librarian.shell.outcome_request import MainPublication
from librarian.shell.outcome_scope import OUTCOME_SCOPE
from librarian.shell.results import Results, outcomes_at
from standards_testkit.helpers import GIT
from std import runtime
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, to
from std.result import raised

from checks.cli import commanded
from checks.plan import receipts
from tests.queue_data import (
    PARTS,
    QueueCase,
    checkout,
    delta_fixture,
    landed,
    queue_event,
    remote_refs,
    revision,
    verify_at,
)
from tests.queue_scenarios import queued
lazy from checks.plan.host import Shell


def planned_keys(path: Path) -> FrozenList[UnitAddress]:
    return raised(read_plan(path) > runtime.run).keys


def exporting(supplied: Shell, *, directory: Path) -> Shell:
    directory.mkdir()
    return queue_event(
        amend(
            supplied,
            to(
                Shell,
                environment=supplied.environment
                | FrozenOrderedDict.of({
                    "GITHUB_SHA": revision(supplied.folder),
                    "GITHUB_RUN_ATTEMPT": "2",
                    "GITHUB_RUN_ID": "91",
                    "STANDARDS_QUEUE_EVIDENCE": str(directory),
                }),
            ),
        )
    )


def receipt(project: Path, *, folder: Path) -> Path:
    tree = revision(project, "HEAD^{tree}")
    return folder / f"queue-{tree}-2.json"


def read_evidence(artifact: Path) -> receipts.Evidence:
    text = artifact.read_text(encoding="utf-8")
    return raised(Json(receipts.Evidence).parse(text))


def test_exact_proof_checks_eligibility_and_exports_no_new_keys(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, _ = queued(tmp_path)
    directory = tmp_path / "outgoing"
    supplied = exporting(
        verify_at(project, scope="merge/17"), directory=directory
    )
    assert commanded(supplied, given=("verify", "--proof", "reuse")) == 0
    output = capsys.readouterr()
    assert "after checking eligibility" in output.out
    assert "s elapsed" not in output.err
    exported = read_evidence(receipt(project, folder=directory))
    assert not exported.passes
    assert exported.receipt.checkout.commit == revision(project)
    assert exported.receipt.run == "github-91-2"
    assert not exported.receipt.coverage.executions


@pytest.mark.parametrize("quick_status", FrozenList(0, 1))
def test_queue_requires_static_checks_before_tests_and_commands(
    tmp_path: Path,
    quick_status: int,
) -> None:
    parts = PARTS + '[[check]]\nname = "cases"\ncommand = ["cases"]\n'
    project, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN, parts=parts)
    directory = tmp_path / "outgoing"
    fixture = delta_fixture(
        project, status=0, scope="merge/17", quick_status=quick_status
    )
    supplied = exporting(fixture, directory=directory)
    result = commanded(supplied, given=("verify", "--proof", "reuse"))
    assert result == quick_status
    calls = (tmp_path / "calls").read_text()
    if quick_status:
        assert calls == "quick\n"
        assert not any(directory.iterdir())
        return
    assert calls == "quick\ntest\ncases\n"
    exported = read_evidence(receipt(project, folder=directory))
    assert len(exported.passes) == 3


def queued_change(project: Path, *, status: int) -> Shell:
    landed(project)
    initial = delta_fixture(project, status=status, scope="main")
    assert commanded(initial, given=("run",)) == 0
    retained(initial, artifact=None)
    return amend(
        initial,
        to(
            Shell,
            environment=initial.environment
            | FrozenOrderedDict.of({"FIXTURE": "changed"}),
        ),
    )


def main_at(folder: Path) -> Shell:
    checkout(folder, branch="main")
    main = delta_fixture(folder, status=0, scope="main")
    return amend(
        main,
        to(
            Shell,
            environment=main.environment
            | FrozenOrderedDict.of({"FIXTURE": "changed"}),
        ),
    )


def executions_of(verified: Path) -> FrozenList[str]:
    expected = receipts.expected(verified).read_text()
    return raised(Json(receipts.Expected).parse(expected)).coverage.executions


def retained(
    main: Shell,
    *,
    artifact: Path | None,
) -> None:
    commit = revision(main.folder)
    folder = main.folder.parent / f"{main.folder.name}-plans"
    folder.mkdir()
    plan = folder / "main.json"
    verified = folder / "verified.json"
    stream = StringIO()
    assert (
        commanded(
            amend(main, to(Shell, write=stream.write)),
            given=(
                "outcome-plan",
                commit,
                "--verification-keys",
                str(verified),
            ),
        )
        == 0
    )
    _ = plan.write_text(stream.getvalue())
    repo = pygit2.Repository(main.folder)
    if artifact is not None:
        evidence = read_evidence(artifact)
        assert evidence.receipt.checkout.commit == commit
        assert evidence.receipt.checkout.tree == revision(
            main.folder, "HEAD^{tree}"
        )
        assert evidence.receipt.coverage.executions == executions_of(verified)
        assert all(key in planned_keys(verified) for key in evidence.passes)
        observations = outcomes_at(repo, environment=main.environment)
        observations.put(
            FrozenOrderedDict.of_pairs(
                (
                    Key(key),
                    Observed(
                        outcome=Passed(), commit=Commit(commit), evidence=kind
                    ),
                )
                for key, kind in evidence.passes.items()
            )
        )
    target = Results(repository=repo, environment=GIT)
    publishing = target.publish(MainPublication(path=plan))
    assert raised(publishing > runtime.run(core_limit=1))


@pytest.mark.parametrize("status", FrozenList(0, 1))
def test_only_the_successful_queue_delta_reaches_retention(
    tmp_path: Path,
    status: int,
) -> None:
    project, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    changed = queued_change(project, status=status)
    directory = tmp_path / "outgoing"
    supplied = exporting(
        amend(
            changed,
            to(
                Shell,
                environment=changed.environment
                | FrozenOrderedDict.of({OUTCOME_SCOPE: "merge/17"}),
            ),
        ),
        directory=directory,
    )
    before = remote_refs(project)
    assert commanded(supplied, given=("verify", "--proof", "reuse")) == status
    assert remote_refs(project) == before
    assert (tmp_path / "calls").read_text() == "quick\ntest\ntest\n"
    if status:
        assert not any(directory.iterdir())
        return
    artifact = receipt(project, folder=directory)
    exported = read_evidence(artifact)
    assert len(exported.passes) == 1
    assert not exported.receipt.coverage.executions
    main = main_at(tmp_path / "retain")
    assert commanded(main, given=("verify",)) == 1
    retained(main, artifact=artifact)
    assert commanded(main_at(tmp_path / "verify"), given=("verify",)) == 0
    assert (tmp_path / "calls").read_text() == "quick\ntest\ntest\n"


def test_fresh_queue_receipt_verifies_only_the_landed_checkout_without_publishing_keys(
    tmp_path: Path,
) -> None:
    project, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    landed(project)
    directory = tmp_path / "outgoing"
    uncontrolled = amend(
        delta_fixture(project, status=0, scope="merge/17"),
        to(Shell, profile=None),
    )
    supplied = exporting(uncontrolled, directory=directory)
    assert commanded(supplied, given=("verify", "--proof", "reuse")) == 0
    assert not (
        Path(pygit2.Repository(project).path) / receipts.RECEIPT
    ).exists()
    artifact = receipt(project, folder=directory)
    evidence = read_evidence(artifact)
    assert not evidence.passes
    assert len(evidence.receipt.coverage.executions) == 2
    trusted = amend(main_at(tmp_path / "retain"), to(Shell, profile=None))
    matching = FrozenOrderedDict.of({"FIXTURE": "initial"})
    retained(
        amend(trusted, to(Shell, environment=trusted.environment | matching)),
        artifact=artifact,
    )
    assert_retained(tmp_path, evidence=evidence)
    assert commanded(supplied, given=("verify",)) == 1
    assert (tmp_path / "calls").read_text() == "quick\ntest\n"


def assert_retained(
    tmp_path: Path,
    *,
    evidence: receipts.Evidence,
) -> None:
    matching = FrozenOrderedDict.of({"FIXTURE": "initial"})
    main = amend(main_at(tmp_path / "verify"), to(Shell, profile=None))
    assert commanded(main, given=("verify",)) == 1
    environment = (
        main.environment
        | matching
        | FrozenOrderedDict.of({
            receipts.IMPORTED: raised(Json(Receipt).render(evidence.receipt)),
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": evidence.receipt.checkout.commit,
        })
    )
    confirmed = amend(main, to(Shell, environment=environment))
    assert commanded(confirmed, given=("verify",)) == 0
    assert commanded(queue_event(confirmed), given=("verify",)) == 1
    assert commanded(main, given=("run", "missing")) == 2
    assert commanded(confirmed, given=("verify",)) == 1
