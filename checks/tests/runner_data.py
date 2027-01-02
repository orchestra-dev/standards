from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from standards_testkit.fakes import Spy, Told
from standards_testkit.runner import (
    Trace,
    host,
    record_calls,
    synced_run,
    told,
    write,
)
from standards_testkit.worktrees import commit_index, tracked
from std.collections import FrozenList, OrderedSequence
from std.effect import settled
from std.result import Ok, raised
from std.runtime import run
lazy from std.effect import Effect

from checks.base.values import Failed, Finding, Passed, Verdict
from checks.plan.declaration import Check, CheckWork, Command
from checks.plan.package import Run
from checks.plan.selection import Selection
from checks.plan.units import Matching, PerCase, Units
lazy from checks.plan.declaration import Context

FAIL: Final = Command(argv=FrozenList("fail"))


def file_of(test_id: str) -> str:
    file, _, _ = test_id.partition("::")
    return file


def unstaged(path: Path, *, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")


PLAN: Final = Selection(mode="verify")


MUTATE: Final = Selection(mode="mutate")


LIB: Final = "def f():\n    return 1\n\n\ndef g():\n    return 2\n"


TESTED: Final = """\
from lib import {function}


def test_{function}():
    assert {function}()
"""


def collected_module(path: PurePosixPath) -> bool:
    return path.name.startswith("test_")


def case_check(given: Spy[FrozenList[str]], *, failing: Spy[str]) -> Check:
    def tested(_: Context, *, selected: OrderedSequence[str]) -> CheckWork:
        given.record(FrozenList.of(selected))
        found = FrozenList.of(
            Finding(
                rule="pytest:failure",
                message="f",
                path=PurePosixPath(file_of(path)),
                line=4,
            )
            for path in failing.seen()
            if path in selected
        )
        result = Verdict(status=Failed() if found else Passed(), findings=found)
        return settled(Ok(result))

    return Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
    )


def write_tested(project: Path) -> None:
    write(project / "lib.py", text=LIB)
    for name, function in (("a", "f"), ("b", "g")):
        write(
            project / f"tests/test_{name}.py",
            text=TESTED.format(function=function),
        )
    write(project / "tests/helpers.py", text="VALUE = 1\n")


def committed_tests(project: Path) -> None:
    write(
        project / "pyproject.toml", text='[tool.pytest]\npythonpath = ["."]\n'
    )
    tracked(project)
    _ = commit_index(project)


def record_tests(
    project: Path,
    *,
    selected: OrderedSequence[str],
) -> Effect[None, OSError]:
    return record_calls(
        project, traces=chosen_traces(project, selected=selected)
    )


def chosen_traces(
    project: Path,
    *,
    selected: OrderedSequence[str],
) -> Iterator[Trace]:
    for name, function in (("a", "f"), ("b", "g")):
        file = f"tests/test_{name}.py"
        test = f"test_{function}"
        if selected and f"{file}::{test}" not in selected:
            continue
        if (project / file).exists():
            yield Trace(
                path=project / file,
                test=test,
                source=project / "lib.py",
                function=function,
            )


def recorded_tests(project: Path) -> None:
    committed_tests(project)
    recording = record_tests(project, selected=FrozenList())
    raised(recording > run(core_limit=1))


def is_lib_py(path: PurePosixPath) -> bool:
    return path == PurePosixPath("lib.py")


def reported_sync(work: Path, *, begun: Run) -> Told:
    status = synced_run(begun, kept=host(work))
    return told(work, status=status)
