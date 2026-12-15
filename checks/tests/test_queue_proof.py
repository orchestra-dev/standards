from dataclasses import replace
from enum import Enum, auto
from functools import partial
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import GIT, PINS, entry, pin_files
from standards_testkit.runner import FakeLanguage, loadable
from standards_testkit.shells import cache_at, committed, shell
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.values import Reason, Skipped, Verdict
from checks.cli import commanded
from checks.plan.declaration import Check, Command
from checks.runtime.git import git
from checks.runtime.installed_tools import PYTHON_TOOLS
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
        write(project, files=FrozenOrderedDict(tool_metadata()))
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
    return "version = 1\n" + "".join(
        f'\n[[package]]\nname = "{name}"\nversion = "{version}"\n'
        for name, version in distribution_versions()
    )


def fixture_files(parts: str) -> FrozenOrderedDict[str, str]:
    pins = pin_files()
    _, heading, tools = pins.get("checks.toml", "").partition("\n[tools]\n")
    return FrozenOrderedDict.of({
        **pins,
        ".gitignore": ".venv\n",
        "checks.toml": parts + heading + tools,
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
    supplied: Shell, *, capsys: pytest.CaptureFixture[str]
) -> str:
    _ = capsys.readouterr()
    ordinary = commanded(supplied, given=("verify",))
    assert '"check":"test"' in capsys.readouterr().out
    assert commanded(supplied, given=("verify", "--reuse-proof")) == ordinary
    return capsys.readouterr().out


@pytest.mark.parametrize("fixture", FrozenList(("initial", "changed")))
def test_queue_reuses_only_matching_declared_inputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fixture: str
) -> None:
    fresh, head = queued(tmp_path)
    assert git_at(fresh, "rev-parse", "HEAD^2") == head
    supplied = verify_at(fresh, scope="merge/17", fixture=fixture)
    output = checked_both_ways(supplied, capsys=capsys)
    assert ("reused complete pass" in output) == (fixture == "initial")
    assert ('"check":"test"' in output) == (fixture == "changed")


def test_queue_reuses_a_proof_without_test_inputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fresh, _ = queued(tmp_path, parts=PART)
    supplied = verify_at(fresh, scope="merge/17")
    assert "reused complete pass" in checked_both_ways(supplied, capsys=capsys)


def test_queue_rechecks_a_file_only_test_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fresh, _ = queued(tmp_path)
    _ = git_at(fresh, "push", "origin", f":{PR}")
    supplied = verify_at(fresh, scope="merge/17")
    output = checked_both_ways(supplied, capsys=capsys)
    assert "reused complete pass" not in output
    assert '"check":"test"' in output


def test_queue_falls_back_for_a_different_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
