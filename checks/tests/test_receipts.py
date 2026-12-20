from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final

import pygit2
import pytest
from standards_testkit.helpers import GIT
from standards_testkit.runner import FakeLanguage, loadable, recorded_in
from standards_testkit.shells import AT_PINS, cache_at, committed, faked, shell
from std.collections import FrozenList, FrozenOrderedDict

from checks.cli import commanded
from checks.plan.declaration import Check, Command, Finished, Invocation
from checks.runtime import receipts
lazy from checks.runtime.shell import Shell

PART: Final = '[[part]]\nlanguage = "python"\npath = "."\ntest-env = ["MODE"]\n'


def example(folder: Path) -> Shell:
    project = folder / "project"
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PART,
            "main.py": "VALUE = 1\n",
        }),
    )
    return subject(project)


def subject(
    project: Path,
    *,
    mode: str = "one",
    program: str = "test",
) -> Shell:
    def invoke(invocation: Invocation) -> Finished:
        match invocation.argv:
            case [("lint" | "test" | "alternate") as name]:
                with (project.parent / "executed").open(
                    "a", encoding="utf-8"
                ) as log:
                    _ = log.write(f"{name}\n")
                if name == "test" and mode == "changed":
                    _ = (project / "main.py").write_text("VALUE = 3\n")
                return Finished(status=int(name == "test" and mode == "fail"))
            case _:
                return AT_PINS.run(invocation)

    checks = FrozenList(
        Check(
            name=name,
            run=Command(argv=FrozenList((command,))),
            checkers=FrozenList(),
        )
        for name, command in (("lint", "lint"), ("test", program))
    )
    return shell(
        project,
        tools=faked(invoke),
        environment=GIT
        | cache_at(project.parent / "cache")
        | FrozenOrderedDict.of({"MODE": mode}),
        known=FrozenOrderedDict.of({
            "python": partial(loadable, FakeLanguage(declared=checks))
        }),
    )


def test_a_receipt_verifies_the_last_full_run_without_ever_skipping_execution(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("verify",)) == 1
    assert commanded(supplied, given=("run",)) == 0
    first = receipts.local(supplied)
    assert first is not None
    assert len(first.executions) == 2
    assert not recorded_in(supplied.folder)
    assert commanded(supplied, given=("verify",)) == 0
    assert receipts.local(supplied) == first
    assert (tmp_path / "executed").read_text() == "lint\ntest\n"
    assert commanded(supplied, given=("run",)) == 0
    second = receipts.local(supplied)
    assert second is not None
    assert first.run != second.run
    assert (tmp_path / "executed").read_text() == "lint\ntest\nlint\ntest\n"
    assert commanded(supplied, given=("verify",)) == 0


@pytest.mark.parametrize(
    "later", FrozenList((("run", "--static"), ("run", "."), ("run", "missing")))
)
def test_a_partial_rerun_retires_the_previous_receipt(
    tmp_path: Path,
    later: tuple[str, str],
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    _ = commanded(supplied, given=later)
    assert receipts.local(supplied) is None
    assert commanded(supplied, given=("verify",)) == 1


def test_a_failure_invalidates_every_check_even_when_inputs_are_restored(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    assert commanded(subject(supplied.folder, mode="fail"), given=("run",)) == 1
    assert commanded(supplied, given=("verify",)) == 1


def test_a_changed_checkout_cannot_issue_a_receipt(tmp_path: Path) -> None:
    supplied = example(tmp_path)
    assert (
        commanded(subject(supplied.folder, mode="changed"), given=("run",)) == 2
    )
    assert receipts.local(supplied) is None
    assert commanded(supplied, given=("verify",)) == 1


def test_verification_binds_the_invocation_declared_input_index_and_tree(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    project = supplied.folder
    assert commanded(supplied, given=("run",)) == 0
    assert commanded(subject(project, mode="two"), given=("verify",)) == 1
    assert (
        commanded(subject(project, program="alternate"), given=("verify",)) == 1
    )
    _ = (project / "main.py").write_text("VALUE = 2\n")
    assert commanded(supplied, given=("verify",)) == 1
    index = pygit2.Repository(project).index
    index.add("main.py")
    index.write()
    _ = (project / "main.py").write_text("VALUE = 1\n")
    assert commanded(supplied, given=("verify",)) == 1


def test_unreadable_or_superseded_run_information_is_unproven(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    folder = Path(pygit2.Repository(supplied.folder).path)
    run = (folder / receipts.CURRENT).read_text()
    _ = (folder / receipts.CURRENT).write_text("new")
    assert commanded(supplied, given=("verify",)) == 1
    _ = (folder / receipts.CURRENT).write_text(run)
    _ = (folder / receipts.RECEIPT).write_text("{}")
    assert commanded(supplied, given=("verify",)) == 1


def test_a_local_receipt_cannot_stand_in_for_a_merge_group_run(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    event = FrozenOrderedDict.of({"GITHUB_EVENT_NAME": "merge_group"})
    merge = replace(supplied, environment=supplied.environment | event)
    assert commanded(merge, given=("verify",)) == 1
    assert commanded(supplied, given=("verify",)) == 0
