from pathlib import Path

import pytest
from checks.base.values import Failed, Reason, Skipped, Verdict
from checks.plan.declaration import (
    NO_TOOLS,
    Check,
    Command,
    Context,
    Finished,
    Invocation,
    ProgramLookup,
)
from checks.plan.tools import Tool
from checks.runtime.adapters import completed
from checks.runtime.git import worktree
from checks.runtime.installed_tools import installed
from checks.runtime.runner import defer
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_testkit.helpers import LANGUAGES, NO_ENVIRONMENT, PINS, STANDARDS
from standards_testkit.shells import (
    calls,
    context,
    faked,
    log,
    printed,
    recorded,
    shell,
)
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import repository, write


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return repository(tmp_path)


@defer
def selected(given: Context, *, selected: OrderedSequence[str]) -> Verdict:
    return Verdict(
        status=Failed(
            reason=Reason(text=f"{given.project} {','.join(selected)}"),
        ),
    )


def test_a_context_keeps_its_logs_beside_the_project_or_above_it(
    work: Path,
    tmp_path: Path,
) -> None:
    given = context(work)
    assert given.project == work
    assert given.standards == STANDARDS
    assert given.pins == PINS
    assert given.snapshot == worktree(work)
    assert given.logs == tmp_path / "logs"
    assert given.languages == LANGUAGES
    assert given.jobs == 1
    assert given.tools is NO_TOOLS
    assert given.plan_mutations is None
    assert given.environment == FrozenOrderedDict()
    (work / "part").mkdir()
    assert context(work / "part").logs == tmp_path / "logs"
    assert context(work, logs=tmp_path / "kept").logs == tmp_path / "kept"


def test_running_a_check_returns_its_verdict_or_runs_its_step(
    work: Path,
) -> None:
    given = context(work)
    skipped = Verdict(status=Skipped(reason=Reason(text="no tool")))
    assert (
        ran(Check(name="a", run=skipped, checkers=FrozenList()), given=given)
        == skipped
    )
    step = Check(name="b", run=selected, checkers=FrozenList())
    assert ran(step, given=given) == Verdict(
        status=Failed(reason=Reason(text=f"{work} ")),
    )
    assert ran(step, given=given, selected=("x", "y")) == Verdict(
        status=Failed(reason=Reason(text=f"{work} x,y")),
    )


def test_a_check_that_runs_a_command_fails_naming_it(work: Path) -> None:
    command = Check(
        name="lint",
        run=Command(argv=FrozenList(("x",))),
        checkers=FrozenList(),
    )
    with pytest.raises(AssertionError, match=r"^lint$"):
        _ = ran(command, given=context(work))


def test_a_check_s_log_is_read_from_the_logs(work: Path) -> None:
    given = context(work)
    write(given.logs, files=FrozenOrderedDict.of({"lint.log": "found\n"}))
    assert log(given, check="lint") == "found\n"


def test_recorded_lines_are_read_beside_the_project(work: Path) -> None:
    assert recorded(work, name="calls") == ()
    assert calls(work) == ()
    write(
        work.parent,
        files=FrozenOrderedDict.of({"calls": "a\nb\n", "other": "c\n"}),
    )
    assert recorded(work, name="other") == ("c",)
    assert calls(work) == ("a", "b")


def test_printed_answers_with_the_text_on_stderr_and_the_status() -> None:
    done = printed("it's", status=3)(
        Invocation(argv=FrozenList(("x",)), cwd="/", env=NO_ENVIRONMENT),
    )
    assert done == Finished(status=3, stdout=b"", stderr=b"it's")


def test_faked_tools_locate_every_program_but_the_missing() -> None:
    tools = faked(printed(), "gone")
    empty = FrozenOrderedDict[str, str]()
    assert tools.locate(ProgramLookup(program="here", environment=empty)) == (
        "here"
    )
    assert (
        tools.locate(ProgramLookup(program="gone", environment=empty)) is None
    )


def test_at_pins_every_tool_reports_the_pinned_versions(tmp_path: Path) -> None:
    versions = PINS.versions().values()
    probed = Tool(
        pin="UV",
        version=FrozenList(("anything", "--version")),
        install="",
    )
    host = shell(tmp_path)
    found = completed(installed(host, argv=probed.version))
    assert found == " ".join(versions)
