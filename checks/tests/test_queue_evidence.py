from dataclasses import replace
from hashlib import sha256
from io import StringIO
from pathlib import Path, PurePosixPath
from typing import Final

import pygit2
import pytest
from librarian.core.digests import TreeId
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    plan_json,
    read_plan,
)
from librarian.shell.infrastructure.outcome_notes.transport import (
    SnapshotRemote,
)
from librarian.shell.outcome_publication import publish
from librarian.shell.outcome_request import MainPublication
from standards_testkit.helpers import GIT
from std.collections import FrozenList, FrozenOrderedDict

from checks.cli import commanded
from checks.runtime import queue_evidence
from checks.runtime.merge_group_outcomes.program import ResolutionError
from checks.runtime.outcome_publication import with_scope
from checks.runtime.reconcile_outcomes import queue
from tests.test_queue_proof import (
    PR,
    QueueCase,
    delta_fixture,
    git_at,
    queue_event,
    queued,
    verify_at,
)
lazy from checks.runtime.shell import Shell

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


def exporting(supplied: Shell, *, directory: Path) -> Shell:
    directory.mkdir()
    return queue_event(
        replace(
            supplied,
            environment=supplied.environment
            | FrozenOrderedDict.of({
                "GITHUB_SHA": git_at(supplied.folder, "rev-parse", "HEAD"),
                "GITHUB_RUN_ATTEMPT": "2",
                "STANDARDS_QUEUE_EVIDENCE": str(directory),
            }),
        )
    )


def receipt(project: Path, *, folder: Path) -> Path:
    tree = git_at(project, "rev-parse", "HEAD^{tree}")
    return folder / f"queue-{tree}-2.json"


def test_exact_proof_exports_no_new_keys_and_skips_planning(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, _ = queued(tmp_path)
    directory = tmp_path / "outgoing"
    supplied = exporting(
        verify_at(project, scope="merge/17"), directory=directory
    )
    assert commanded(supplied, given=("verify", "--reuse-proof")) == 0
    output = capsys.readouterr()
    assert "without per-unit planning" in output.out
    assert output.err.count("checks queue:") == 1
    assert "within the 300s target (report only)" in output.err
    assert read_plan(receipt(project, folder=directory)) == OutcomePlan(
        commit=git_at(project, "rev-parse", "HEAD"), keys=FrozenList()
    )


def queued_change(project: Path, *, status: int) -> Shell:
    _ = git_at(project, "push", "origin", f":{PR}", "HEAD:refs/heads/main")
    initial = with_scope(delta_fixture(project, status=status), scope="main")
    assert commanded(initial, given=("run",)) == 0
    retained(initial, artifact=None)
    return replace(
        initial,
        environment=initial.environment
        | FrozenOrderedDict.of({"FIXTURE": "changed"}),
    )


def main_at(folder: Path, *, origin: Path) -> Shell:
    _ = git_at(
        origin,
        "clone",
        "--branch",
        "main",
        str(origin / "origin.git"),
        str(folder),
    )
    main = with_scope(delta_fixture(folder, status=0), scope="main")
    return replace(
        main,
        environment=main.environment
        | FrozenOrderedDict.of({"FIXTURE": "changed"}),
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


def retained(
    main: Shell,
    *,
    artifact: Path | None,
) -> None:
    revision = git_at(main.folder, "rev-parse", "HEAD")
    tree = git_at(main.folder, "rev-parse", "HEAD^{tree}")
    folder = main.folder.parent / f"{main.folder.name}-plans"
    folder.mkdir()
    plan = folder / "main.json"
    verified = folder / "verified.json"
    stream = StringIO()
    assert (
        commanded(
            replace(main, write=stream.write),
            given=(
                "outcome-plan",
                revision,
                "--verification-keys",
                str(verified),
            ),
        )
        == 0
    )
    _ = plan.write_text(stream.getvalue())
    repo = pygit2.Repository(main.folder)
    if artifact is not None:
        head = queue.HeadCommit(id=Commit(revision), tree_id=TreeId(tree))
        queue.stage(
            repo,
            plan=plan,
            verified=verified,
            repository=PROJECT,
            fetch=responses(head, text=artifact.read_text(encoding="utf-8")),
        )
    target = SnapshotRemote(repository=repo, remote="origin", environment=GIT)
    assert publish(target, request=MainPublication(path=plan))


@pytest.mark.parametrize("status", FrozenList((0, 1)))
def test_only_the_successful_queue_delta_reaches_retention(
    tmp_path: Path,
    status: int,
) -> None:
    project, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    changed = queued_change(project, status=status)
    directory = tmp_path / "outgoing"
    supplied = exporting(
        with_scope(changed, scope="merge/17"), directory=directory
    )
    before = git_at(project, "ls-remote", "origin")
    assert commanded(supplied, given=("verify", "--reuse-proof")) == status
    assert git_at(project, "ls-remote", "origin") == before
    assert (tmp_path / "calls").read_text() == "quick\ntest\ntest\n"
    if status:
        assert not any(directory.iterdir())
        return
    artifact = receipt(project, folder=directory)
    assert len(read_plan(artifact).keys) == 1
    main = main_at(tmp_path / "retain", origin=tmp_path)
    assert commanded(main, given=("verify",)) == 1
    retained(main, artifact=artifact)
    assert (
        commanded(
            main_at(tmp_path / "verify", origin=tmp_path), given=("verify",)
        )
        == 0
    )
    assert (tmp_path / "calls").read_text() == "quick\ntest\ntest\n"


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

    with pytest.raises(ResolutionError):
        _ = queue.download(
            HEAD, repository=PROJECT, fetch=altered, limit=len(text.encode())
        )


@pytest.mark.parametrize(
    "text",
    FrozenList((
        plan_json(replace(PLAN, commit="f" * 40)),
        plan_json(replace(PLAN, keys=FrozenList(("d" * 64,)))),
        plan_json(replace(PLAN, keys=FrozenList((KEY, KEY)))),
        plan_json(PLAN).strip(),
        plan_json(PLAN).replace('"version":1', '"version":2'),
        "{}",
    )),
)
def test_only_canonical_verified_keys_at_the_landed_revision_are_accepted(
    tmp_path: Path,
    text: str,
) -> None:
    with pytest.raises((ResolutionError, ValueError)):
        _ = queue.accepted(
            text, verification=PLAN, destination=tmp_path / "receipt"
        )


def test_every_part_must_supply_a_pass_at_the_queue_commit(
    tmp_path: Path,
) -> None:
    project, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    missing = tmp_path / "part.json"
    with pytest.raises(FileNotFoundError):
        _ = queue_evidence.part_keys((missing,), commit=HEAD.id)
    _ = missing.write_text(plan_json(PLAN))
    with pytest.raises(ValueError, match="different commit"):
        _ = queue_evidence.part_keys((missing,), commit="9" * 40)
    with pytest.raises(ValueError, match="unambiguous"):
        _ = queue_evidence.confirmed(
            pygit2.Repository(project), commit=HEAD.id, keys=(KEY,)
        )
