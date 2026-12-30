from dataclasses import replace
from functools import partial
from itertools import count
from pathlib import Path

import pygit2
import pytest
from pygit2.enums import ResetMode
from standards_testkit.runner import FakeLanguage, loadable
from standards_testkit.worktrees import track
from std.collections import FrozenList, FrozenOrderedDict

from checks.cli import commanded
from checks.plan.declaration import Command
from tests.queue_data import (
    MAIN,
    PART,
    PR,
    SKIPPED,
    QueueCase,
    delta_fixture,
    origin_for,
    queue_event,
    remote_refs,
    revision,
    verify_at,
)
from tests.queue_scenarios import queued
lazy from checks.plan.host import Shell


def checked_both_ways(
    supplied: Shell,
    *,
    capsys: pytest.CaptureFixture[str],
) -> str:
    _ = capsys.readouterr()
    ordinary = commanded(supplied, given=("verify",))
    assert '"check":"test"' in capsys.readouterr().out
    assert commanded(supplied, given=("verify", "--reuse-proof")) == ordinary
    return capsys.readouterr().out


@pytest.mark.parametrize("fixture", FrozenList(("initial", "changed")))
def test_queue_reuses_only_matching_declared_inputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fixture: str,
) -> None:
    fresh, head = queued(tmp_path)
    assert revision(fresh, "HEAD^2") == head
    supplied = verify_at(fresh, scope="merge/17", fixture=fixture)
    output = checked_both_ways(supplied, capsys=capsys)
    assert ("reused complete pass" in output) == (fixture == "initial")
    assert ('"check":"test"' in output) == (fixture == "changed")


def test_queue_reuses_a_proof_without_test_inputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, _ = queued(tmp_path, parts=PART)
    supplied = queue_event(verify_at(fresh, scope="merge/17"))
    assert "reused complete pass" in checked_both_ways(supplied, capsys=capsys)


def test_queue_rechecks_a_file_only_test_input(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fixture = tmp_path / "fixture.txt"
    _ = fixture.write_text("initial", encoding="utf-8")
    fresh, _ = queued(
        tmp_path,
        parts=PART + 'test-files = ["FIXTURE"]\n',
        fixture=str(fixture),
    )
    supplied = verify_at(fresh, scope="merge/17", fixture=str(fixture))
    assert "reused complete pass" in checked_both_ways(supplied, capsys=capsys)

    _ = fixture.write_text("changed", encoding="utf-8")
    output = checked_both_ways(supplied, capsys=capsys)
    assert "reused complete pass" not in output
    assert '"check":"test"' in output


def test_queue_rechecks_exception_counts_against_its_first_parent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, _ = queued(tmp_path, scenario=QueueCase.RAISED_COUNTS)
    _ = capsys.readouterr()
    supplied = verify_at(fresh, scope="merge/17")
    assert commanded(supplied, given=("verify",)) == 1
    ordinary = capsys.readouterr()
    assert commanded(supplied, given=("verify", "--reuse-proof")) == 1
    reused = capsys.readouterr()
    assert "reused complete pass" in reused.out
    assert "raises `count` from 1 to 2" in reused.err
    assert reused.err == ordinary.err


def test_queue_rejects_higher_counts_before_running_unproven_checks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, _ = queued(tmp_path, scenario=QueueCase.RAISED_COUNTS)
    supplied = queue_event(delta_fixture(fresh, status=0))
    assert commanded(supplied, given=("verify", "--reuse-proof")) == 1
    assert "raises `count` from 1 to 2" in capsys.readouterr().err
    assert not (tmp_path / "calls").exists()


def test_queue_falls_back_when_origin_retires_the_source_snapshot(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, _ = queued(tmp_path)
    origin_for(fresh).references.delete(PR)
    supplied = verify_at(fresh, scope="merge/17")
    output = checked_both_ways(supplied, capsys=capsys)
    assert "reused complete pass" not in output
    assert '"check":"test"' in output


def test_queue_falls_back_for_a_different_tree(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, head = queued(tmp_path)
    _ = (fresh / "subject").write_text("queue-only change", encoding="utf-8")
    repo = pygit2.Repository(fresh)
    track(fresh / "subject")
    _ = repo.amend_commit(
        repo.head.target, "HEAD", tree=repo.index.write_tree()
    )
    assert revision(fresh, "HEAD^2") == head
    supplied = verify_at(fresh, scope="merge/17")
    output = checked_both_ways(supplied, capsys=capsys)
    assert "reused complete pass" not in output
    assert '"check":"test"' in output


def test_unproven_checks_cannot_publish_a_queue_proof(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, head = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    pygit2.Repository(fresh).reset(head, ResetMode.HARD)
    unproven = replace(SKIPPED, run=Command(argv=FrozenList(("test",))))
    supplied = replace(
        verify_at(fresh, scope="pr/17"),
        languages=FrozenOrderedDict.of({
            "python": partial(
                loadable, FakeLanguage(declared=FrozenList((unproven,)))
            ),
        }),
    )
    assert commanded(supplied, given=("verify", "--publish-proof")) == 1
    assert '"status":"unproven"' in capsys.readouterr().out
    assert not any(
        ref.startswith("refs/notes/standards-queue-proof/")
        for ref in remote_refs(fresh)
    )


def with_elapsed_time(supplied: Shell) -> Shell:
    ticks = count(step=100)

    def clock() -> float:
        return float(next(ticks))

    return replace(supplied, clock=clock)


def assert_above_target(output: str, *, mode: str) -> None:
    assert output.count(f"checks {mode}:") == 1
    assert "above the 300s target (report only)" in output


@pytest.mark.parametrize("status", FrozenList((0, 1)))
def test_queue_runs_only_the_units_with_changed_keys(
    tmp_path: Path,
    status: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    for ref in (MAIN, PR):
        origin_for(fresh).references.delete(ref)
    initial = delta_fixture(fresh, status=status)
    assert commanded(with_elapsed_time(initial), given=("run",)) == 0
    assert_above_target(capsys.readouterr().err, mode="run")
    calls = tmp_path / "calls"
    assert calls.read_text(encoding="utf-8") == "quick\ntest\n"

    before = remote_refs(fresh)
    changed = replace(
        initial,
        environment=initial.environment
        | FrozenOrderedDict.of({
            "FIXTURE": "changed",
            "GH_TOKEN": "fixture",
            "GITHUB_TOKEN": "fixture",
        }),
    )
    assert commanded(changed, given=("verify", "--reuse-proof")) == 1
    assert commanded(queue_event(changed), given=("verify",)) == 1
    assert calls.read_text(encoding="utf-8") == "quick\ntest\n"

    timed = with_elapsed_time(queue_event(changed))
    assert (
        commanded(
            timed,
            given=("verify", "--reuse-proof"),
        )
        == status
    )
    assert calls.read_text(encoding="utf-8") == "quick\ntest\ntest\n"
    assert_above_target(capsys.readouterr().err, mode="queue")
    assert remote_refs(fresh) == before
    if status == 0:
        assert any(
            ref.startswith("refs/worktree/librarian/outcomes/private/")
            and ref.endswith("/outcomes")
            for ref in pygit2.Repository(fresh).references
        )
    assert commanded(changed, given=("verify",)) == 1


def test_queue_does_not_run_checks_when_outcome_fetch_fails(
    tmp_path: Path,
) -> None:
    fresh, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    pygit2.Repository(fresh).remotes.set_url(
        "origin", str(tmp_path / "missing.git")
    )
    supplied = queue_event(delta_fixture(fresh, status=0))
    assert commanded(supplied, given=("verify", "--reuse-proof")) == 2
    assert not (tmp_path / "calls").exists()


def test_queue_does_not_run_checks_when_proof_lookup_fails(
    tmp_path: Path,
) -> None:
    fresh, _ = queued(tmp_path)
    pygit2.Repository(fresh).remotes.set_url(
        "origin", str(tmp_path / "missing.git")
    )
    supplied = queue_event(verify_at(fresh, scope="merge/17"))
    assert commanded(supplied, given=("verify", "--reuse-proof")) == 2


def test_an_existing_tree_proof_cannot_skip_newly_uncontrolled_checks(
    tmp_path: Path,
) -> None:
    project, _ = queued(tmp_path)
    given = replace(delta_fixture(project, status=0), profile=None)
    scoped = replace(
        given,
        environment=given.environment
        | FrozenOrderedDict.of({"LIBRARIAN_OUTCOME_SCOPE": "merge/17"}),
    )
    assert commanded(scoped, given=("verify", "--reuse-proof")) == 1
    assert not (tmp_path / "calls").exists()
    assert (
        commanded(queue_event(scoped), given=("verify", "--reuse-proof")) == 0
    )
    assert (tmp_path / "calls").read_text() == "quick\ntest\n"
