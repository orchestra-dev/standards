from dataclasses import replace
from pathlib import PurePosixPath
lazy from pathlib import Path

from checks.cli import checked
from checks.languages.shared import SCC
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.runtime.pins import read_pins
from standards_testkit import shells
from standards_testkit.helpers import PINS, STANDARDS, ok
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy import pytest

from standards_python.languages import python


def test_every_declared_tool_names_a_pin_of_tools_env() -> None:
    declared = ok(python.tools("home", project="home"))
    assert all(PINS.version(tool.pin) for tool in declared)
    assert all(tool.version and tool.install for tool in declared)


def test_the_language_names_the_command_that_installs_each_tool() -> None:
    assert ok(python.tools("/s", project="/p")) == FrozenList((SCC,))


def test_the_python_language_reads_no_typescript_lock_pin(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = tmp_path / "standards"
    pins = (STANDARDS / "tools.env").read_text(encoding="utf-8")
    write(
        home,
        files=FrozenOrderedDict.of({
            "tools.env": pins.replace("\nKNIP=", "\nKNIP=0.0.1\n#"),
        }),
    )
    (tmp_path / "project").mkdir()
    shell = shells.shell(
        tmp_path / "project",
        environment=FrozenOrderedDict.of({"UV_PYTHON": "unset"}),
    )
    found = checked(
        Part(language="python", path=PurePosixPath()),
        selection=Selection(mode="verify"),
        shell=replace(shell, home=home),
        pins=ok(read_pins(home)),
    )
    assert found == 2
    assert "KNIP" not in capsys.readouterr().err
