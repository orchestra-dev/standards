from pathlib import PurePosixPath
lazy from pathlib import Path

from checks.cli import checked
from checks.languages.metrics import SCC
from checks.plan.host import Shell
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.runtime.installed_tools import read_pins
from standards_python.languages import python
from standards_testkit import shells
from standards_testkit.helpers import PINS, ok, pin_files
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, to
lazy import pytest


def test_every_declared_tool_names_a_pin() -> None:
    declared = ok(python.tools("home", project="home"))
    assert all(PINS.version(tool.pin) for tool in declared)
    assert all(tool.version and tool.template(PINS) for tool in declared)


def test_the_language_names_the_command_that_installs_each_tool() -> None:
    assert ok(python.tools("/s", project="/p")) == FrozenList((SCC,))


def test_the_python_language_reads_no_typescript_lock_pin(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = tmp_path / "standards"
    write(home, files=pin_files())
    (tmp_path / "project").mkdir()
    shell = shells.shell(
        tmp_path / "project",
        environment=FrozenOrderedDict.of({"UV_PYTHON": "unset"}),
    )
    pins = ok(read_pins(home))
    found = checked(
        Part(language="python", path=PurePosixPath()),
        selection=Selection(mode="verify"),
        shell=amend(shell, to(Shell, home=home)),
        pins=pins,
    )
    assert found == 2
    assert "KNIP" not in capsys.readouterr().err
