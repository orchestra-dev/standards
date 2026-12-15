from pathlib import PurePath
from typing import Final

from checks.plan.selection import Selection
from std.collections import FrozenList

from standards_testkit.contexts import LogsLocation, logs_of
from standards_testkit.fakes import chosen, edited, path_of

WORK: Final = PurePath("/t/work")


def test_a_missing_path_reads_as_the_working_folder() -> None:
    assert not path_of(None)
    assert path_of(WORK) == "/t/work"
    assert path_of("a.log") == "a.log"


def test_a_run_without_a_selection_runs_every_check() -> None:
    assert chosen(None) == Selection()
    picked = Selection(mode="verify")
    assert chosen(picked) is picked


def test_only_edit_edits_its_arguments() -> None:
    assert FrozenList(edited(("edit", "a.py", "b.py"))) == ("a.py", "b.py")
    assert FrozenList(edited(("pass", "a.py"))) == ()


def test_logs_sit_beside_the_project_or_above_it_unless_given() -> None:
    assert logs_of(
        WORK, logs=None, location=LogsLocation.BESIDE_PROJECT
    ) == PurePath("/t/logs")
    assert logs_of(
        WORK / "part", logs=None, location=LogsLocation.BESIDE_WORKSPACE
    ) == PurePath(
        "/t/logs",
    )
    assert logs_of(
        WORK, logs=PurePath("/kept"), location=LogsLocation.BESIDE_PROJECT
    ) == PurePath(
        "/kept",
    )
