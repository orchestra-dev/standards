from pathlib import Path
from sys import executable
from typing import Final

import pytest
from standards_testkit.fakes import Spy
from standards_testkit.helpers import PINS, STANDARDS, pinned
from standards_testkit.shells import faked, printed, shell
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.pin_files import NPM_MANIFEST
from checks.plan.declaration import (
    NO_TOOLS,
    Finished,
    Invocation,
    Tools,
)
from checks.plan.tools import Tool, probe
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.adapters import completed
from checks.runtime.installed_tools import (
    RUNTIME,
    installed,
    interpreter,
    standards,
    unpinned,
)

ABSENT: Final = FrozenList(("no-such-tool",))


def test_the_pinned_python_is_found_through_uv(tmp_path: Path) -> None:
    link = tmp_path / "bin/python3"
    link.parent.mkdir()
    link.symlink_to(Path(executable))
    seen = Spy[FrozenList[str]]()

    def finding(invocation: Invocation) -> Finished:
        seen.record(invocation.argv)
        return Finished(status=0, stdout=f"{link}\n".encode())

    pins = PINS
    given = shell(tmp_path, tools=faked(finding))
    found = interpreter(given, pins=pins)
    assert found == str(Path(executable).resolve().parent)
    assert seen.seen() == (
        ("uv", "python", "find", "--no-project", pins.PYTHON),
    )


@pytest.mark.parametrize(
    "tools",
    FrozenList((
        faked(printed("no such python", status=2)),
        faked(printed()),
        NO_TOOLS,
    )),
)
def test_a_pinned_python_uv_does_not_find_is_none(
    tmp_path: Path,
    tools: Tools,
) -> None:
    assert interpreter(shell(tmp_path, tools=tools), pins=PINS) is None


def test_the_standards_are_the_folder_holding_python_version() -> None:
    assert standards() == STANDARDS


def test_a_probe_gives_the_first_line_the_tool_prints(tmp_path: Path) -> None:
    version = faked(printed("tool 1.2.3\nbuilt today\n"))
    tool = shell(tmp_path, tools=version)
    assert completed(installed(tool, argv=("tool",))) == "tool 1.2.3"
    silent = faked(printed())
    quiet = shell(tmp_path, tools=silent)
    assert not completed(installed(quiet, argv=("tool",)))


def test_a_tool_that_cannot_start_or_fails_is_not_installed(
    tmp_path: Path,
) -> None:
    absent = shell(tmp_path, tools=NO_TOOLS)
    assert completed(installed(absent, argv=ABSENT)) is None
    failing = faked(printed("error: no such command", status=101))
    tool = shell(tmp_path, tools=failing)
    assert completed(installed(tool, argv=("tool",))) is None


def versioned(invocation: Invocation) -> Finished:
    printed = FrozenOrderedDict.of({
        "python": "Python 3.15.2",
        "node": "v22.0.0",
        "uv": "uv 0.1.0",
    })
    program, *_ = invocation.argv
    found = printed.get(program)
    return (
        Finished(status=0, stdout=found.encode())
        if found
        else Finished(status=NOT_STARTED)
    )


def test_the_first_tool_missing_or_off_its_pin_is_reported(
    tmp_path: Path,
) -> None:
    pins = pinned(
        FrozenOrderedDict.of({
            "PYTHON": "3.15.2",
            "UV": "0.13.8",
            "NODE": "26.13.1",
        }),
    )
    tools = FrozenList((
        Tool(pin="UV", version=ABSENT, install="install uv"),
        Tool(
            pin="PYTHON",
            version=FrozenList(("python",)),
            install="install python {}",
        ),
        Tool(
            pin="NODE",
            version=FrozenList(("node",)),
            install="install node {}",
        ),
        Tool(pin="UV", version=FrozenList(("uv",)), install="install uv {}"),
    ))
    given = shell(tmp_path, tools=faked(versioned))
    home = Path("standards")
    source = home / "pyproject.toml"
    assert unpinned(given, tools=tools[1:2], pins=pins, home=home) is None
    assert unpinned(given, tools=tools, pins=pins, home=home) == (
        f"nothing is not UV=0.13.8 from {source}; install it with: install uv"
    )
    assert unpinned(given, tools=tools[1:], pins=pins, home=home) == (
        f"v22.0.0 is not NODE=26.13.1 from {home / NPM_MANIFEST}; install it"
        " with: install node 26.13.1"
    )


def test_a_probe_runs_with_the_pin_in_place_of_its_placeholder() -> None:
    pins = pinned(FrozenOrderedDict.of({"RUST": "nightly-2026-11-25"}))
    tool = Tool(
        pin="RUST",
        version=FrozenList(("rustup", "which", "{}")),
        install="install",
    )
    assert FrozenList(probe(tool, pins=pins)) == (
        "rustup",
        "which",
        "nightly-2026-11-25",
    )


def test_every_runtime_tool_names_a_pin() -> None:
    assert all(PINS.version(tool.pin) for tool in RUNTIME)
    assert all(tool.version and tool.install for tool in RUNTIME)


def test_the_runtime_names_the_command_that_installs_each_tool() -> None:
    assert FrozenList(tool.install for tool in RUNTIME) == (
        "uv self update {}",
        "uv python install {}",
    )


def test_the_runtime_probes_each_tool_for_its_version() -> None:
    assert FrozenList(tool.version for tool in RUNTIME) == (
        ("uv", "--version"),
        ("uv", "run", "--no-project", "-q", "python", "-V"),
    )
