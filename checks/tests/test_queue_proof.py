from dataclasses import replace
from enum import Enum, auto
from functools import partial
from itertools import count
from os import environ
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import GIT, PINS, entry, pin_files
from standards_testkit.runner import FakeLanguage, controlled, loadable
from standards_testkit.shells import cache_at, committed, faked, shell
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.values import Reason, Skipped, Verdict
from checks.cli import commanded, proof_for
from checks.plan.declaration import Check, Command, Finished, Invocation
from checks.runtime.git import git
from checks.runtime.installed_tools import PYTHON_TOOLS
from checks.runtime.queue_proof import RUNS_REF, ProofMode, exact_sources
lazy from checks.runtime.shell import Shell

MAIN: Final = "refs/notes/librarian-outcomes-main"
PROOFS: Final = "refs/notes/standards-queue-proof/*"
PR: Final = "refs/notes/librarian-outcomes-pr/17"
PART: Final = '[[part]]\nlanguage = "python"\npath = "."\n'
PARTS: Final = PART + 'test-env = ["FIXTURE"]\n'
SKIPPED: Final = Check(
    name="test",
    run=Verdict(status=Skipped(reason=Reason(text="fixture"))),
    checkers=FrozenList(),
)
KNOWN: Final = FrozenOrderedDict.of({
    "python": partial(loadable, FakeLanguage(declared=FrozenList((SKIPPED,)))),
})


def git_at(project: Path, *args: str) -> str:
    done = git(GIT, *args, directory=str(project))
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def verify_at(project: Path, *, scope: str, fixture: str = "initial") -> Shell:
    if not (project / ".venv").exists():
        metadata = FrozenOrderedDict(tool_metadata())
        write(project, files=metadata)
    environment = GIT | cache_at(project.parent / f"{project.name}-cache")
    return replace(
        shell(
            project,
            known=KNOWN,
            environment=environment
            | FrozenOrderedDict.of({
                "FIXTURE": fixture,
                "LIBRARIAN_OUTCOME_SCOPE": scope,
            }),
        ),
        home=project,
    )


def counted_row(count: int) -> str:
    return entry("subject", rule="tidy") + f"count = {count}\n"


def distribution_versions() -> Iterator[tuple[str, str]]:
    return (
        (name, version)
        for tool, version in PINS.versions().items()
        if (name := PYTHON_TOOLS.get(tool)) is not None
    )


def tool_metadata() -> Iterator[tuple[str, str]]:
    return (
        (
            f".venv/lib/python3/site-packages/{name}-{version}.dist-info/METADATA",
            f"Name: {name}\nVersion: {version}\n",
        )
        for name, version in distribution_versions()
    )


def tool_lock() -> str:
    return 'version = 1\nrequires-python = ">=3.15"\n' + "".join(
        f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
        for name, version in distribution_versions()
    )


def fixture_files(parts: str) -> FrozenOrderedDict[str, str]:
    pins = pin_files()
    _, heading, policy = pins.get("checks.toml", "").partition("\n[budgets]\n")
    return FrozenOrderedDict.of({
        **pins,
        ".gitignore": ".venv\n",
        "fixture.py": "VALUE = 1\n",
        "checks.toml": parts + heading + policy,
        "exceptions.toml": counted_row(2),
        "pyproject.toml": f'[tool.uv]\nrequired-version = "=={PINS.UV}"\n',
        "uv.lock": tool_lock(),
    })


class QueueCase(Enum):
    MATCHED = auto()
    RAISED_COUNTS = auto()
    UNPROVEN = auto()


def queued(
    tmp_path: Path,
    *,
    scenario: QueueCase = QueueCase.MATCHED,
    parts: str = PARTS,
    fixture: str = "initial",
) -> tuple[Path, str]:
    project = tmp_path / "project"
    _ = committed(project, files=fixture_files(parts))
    base = git_at(project, "rev-parse", "HEAD")
    _ = git_at(project, "switch", "-c", "topic")
    head = committed(project, files=FrozenOrderedDict.of({"subject": "data"}))
    origin = str(tmp_path / "origin.git")
    _ = git_at(project, "init", "--bare", origin)
    _ = git_at(project, "remote", "add", "origin", origin)
    _ = git_at(project, "push", "origin", f"{base}:{MAIN}", f"{head}:{PR}")
    if scenario is not QueueCase.UNPROVEN:
        assert (
            commanded(
                verify_at(project, scope="pr/17", fixture=fixture),
                given=("verify", "--publish-proof"),
            )
            == 0
        )
    _ = git_at(project, "switch", "--detach", base)
    if scenario is QueueCase.RAISED_COUNTS:
        _ = committed(
            project,
            files=FrozenOrderedDict.of({"exceptions.toml": counted_row(1)}),
        )
    queue = git_at(
        project,
        "commit-tree",
        f"{head}^{{tree}}",
        "-p",
        "HEAD",
        "-p",
        head,
        "-m",
        "queue fixture",
    )
    _ = git_at(project, "switch", "--detach", queue)
    _ = git_at(project, "push", "origin", "HEAD:refs/heads/queue")
    fresh = tmp_path / "fresh"
    _ = git_at(project, "clone", "--branch", "queue", origin, str(fresh))
    return fresh, head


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
    assert git_at(fresh, "rev-parse", "HEAD^2") == head
    supplied = verify_at(fresh, scope="merge/17", fixture=fixture)
    output = checked_both_ways(supplied, capsys=capsys)
    assert ("reused complete pass" in output) == (fixture == "initial")
    assert ('"check":"test"' in output) == (fixture == "changed")


def test_publication_checks_note_contents_after_a_merge_of_identical_runs(
    tmp_path: Path,
) -> None:
    fresh, head = queued(tmp_path)
    _ = git_at(fresh, "switch", "--detach", head)
    _ = git_at(fresh, "push", "origin", f"HEAD:{RUNS_REF}")
    supplied = verify_at(fresh, scope="merge/17")
    proof = proof_for(
        supplied, number=17, parts=FrozenList(), mode=ProofMode.PUBLISH
    )
    assert proof is not None
    assert not exact_sources(proof, shell=supplied)
    for index, ref in enumerate((MAIN, PR)):
        _ = git_at(
            fresh,
            "fetch",
            "origin",
            f"{ref}:refs/worktree/librarian/outcomes/merge/17/source/{index}",
        )
    same = git_at(
        fresh, "commit-tree", "HEAD^{tree}", "-p", head, "-m", "Merge notes"
    )
    _ = git_at(fresh, "update-ref", RUNS_REF, same)
    assert exact_sources(proof, shell=supplied)
    _ = git_at(fresh, "update-ref", RUNS_REF, "HEAD^")
    assert not exact_sources(proof, shell=supplied)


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


def test_queue_falls_back_when_origin_retires_the_source_snapshot(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, _ = queued(tmp_path)
    _ = git_at(fresh, "push", "origin", f":{PR}")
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
    _ = git_at(fresh, "commit", "-a", "--amend", "--no-edit")
    assert git_at(fresh, "rev-parse", "HEAD^2") == head
    supplied = verify_at(fresh, scope="merge/17")
    output = checked_both_ways(supplied, capsys=capsys)
    assert "reused complete pass" not in output
    assert '"check":"test"' in output


def test_unproven_checks_cannot_publish_a_queue_proof(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fresh, head = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    _ = git_at(fresh, "switch", "--detach", head)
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
    assert not git_at(fresh, "ls-remote", "origin", PROOFS)


def queue_event(shell_at: Shell) -> Shell:
    return replace(
        shell_at,
        environment=shell_at.environment
        | FrozenOrderedDict.of({"GITHUB_EVENT_NAME": "merge_group"}),
    )


def delta_fixture(project: Path, *, status: int) -> Shell:
    supplied = verify_at(project, scope="")
    calls = project.parent / "calls"

    def invoke(invocation: Invocation) -> Finished:
        match invocation.argv:
            case [("quick" | "test") as name]:
                assert "GH_TOKEN" not in invocation.env
                assert "GITHUB_TOKEN" not in invocation.env
                with calls.open("a", encoding="utf-8") as log:
                    _ = log.write(f"{name}\n")
                changed = invocation.env.get("FIXTURE") == "changed"
                if changed:
                    assert "GITHUB_TOKEN" not in environ
                return Finished(
                    status=status if name == "test" and changed else 0
                )
            case _:
                return supplied.tools.run(invocation)

    checks = FrozenList(
        Check(
            name=name,
            run=Command(argv=FrozenList((name,))),
            checkers=FrozenList(),
        )
        for name in ("quick", "test")
    )
    return replace(
        supplied,
        tools=faked(invoke),
        profile=controlled("checks.toml"),
        languages=FrozenOrderedDict.of({
            "python": partial(loadable, FakeLanguage(declared=checks)),
        }),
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
    _ = git_at(fresh, "push", "origin", f":{MAIN}", f":{PR}")
    initial = delta_fixture(fresh, status=status)
    assert commanded(with_elapsed_time(initial), given=("run",)) == 0
    assert_above_target(capsys.readouterr().err, mode="run")
    calls = tmp_path / "calls"
    assert calls.read_text(encoding="utf-8") == "quick\ntest\n"

    before = git_at(fresh, "ls-remote", "origin")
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
    assert git_at(fresh, "ls-remote", "origin") == before
    if status == 0:
        assert "refs/worktree/standards/queue-outcomes" in git_at(
            fresh, "for-each-ref", "--format=%(refname)"
        )
    assert commanded(changed, given=("verify",)) == 1


def test_queue_does_not_run_checks_when_outcome_fetch_fails(
    tmp_path: Path,
) -> None:
    fresh, _ = queued(tmp_path, scenario=QueueCase.UNPROVEN)
    _ = git_at(
        fresh, "remote", "set-url", "origin", str(tmp_path / "missing.git")
    )
    supplied = queue_event(delta_fixture(fresh, status=0))
    assert commanded(supplied, given=("verify", "--reuse-proof")) == 2
    assert not (tmp_path / "calls").exists()


def test_queue_does_not_run_checks_when_proof_lookup_fails(
    tmp_path: Path,
) -> None:
    fresh, _ = queued(tmp_path)
    _ = git_at(
        fresh, "remote", "set-url", "origin", str(tmp_path / "missing.git")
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
