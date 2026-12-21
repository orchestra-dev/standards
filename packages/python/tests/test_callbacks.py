from typing import Final
lazy from pathlib import Path

import pytest
from standards_testkit.helpers import ok
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.callbacks import evaluated, report

FORWARDERS: Final = "src/sample/forward.py"
CALLERS: Final = "src/sample/callers.py"


def reported(root: Path, *, forwarders: str, callers: str) -> FrozenList[str]:
    project = tracked_project(
        root,
        files=FrozenOrderedDict.of({
            FORWARDERS: forwarders,
            CALLERS: callers,
        }),
    )
    return ok(evaluated(project))


def test_report_locates_renamed_imports_and_keyword_callback(
    tmp_path: Path,
) -> None:
    findings = reported(
        tmp_path,
        forwarders=(
            "from std.result import catching as capture, raised as unwrap\n"
            "def forward(operation, *args, **kwargs):\n"
            "    return unwrap(capture(OSError)(operation)(*args, **kwargs))\n"
            "def direct(operation, /, *args):\n"
            "    return operation(*args)\n"
        ),
        callers=(
            "from .forward import forward as read, direct\n"
            "from pathlib import Path as Location\n"
            "from subprocess import run as launch\n"
            "def load(path: Location):\n"
            "    return read(operation=path.read_bytes)\n"
            "def start():\n"
            "    return direct(launch, ['tool'])\n"
        ),
    )

    path_read = (
        "src/sample/callers.py:5:12: immediate-io-callback "
        "`pathlib.Path.read_bytes` runs synchronously through `forward` "
        "at src/sample/forward.py:2:1. "
        "Use `source >> read(bytes)` or move the call into an async `@effect` function."
    )
    process_run = (
        "src/sample/callers.py:7:12: immediate-io-callback "
        "`subprocess.run` runs synchronously through `direct` "
        "at src/sample/forward.py:4:1. "
        "Use `std.command.command`"
    )
    read, launch = findings
    assert read == path_read
    assert launch.startswith(process_run)
    assert "std.command.executed" in launch
    assert "@effect" not in launch


def test_report_ignores_other_execution_and_pure_operations(
    tmp_path: Path,
) -> None:
    findings = reported(
        tmp_path,
        forwarders=(
            "from asyncio import to_thread\n"
            "from std.result import catching, raised\n"
            "def direct(operation, /):\n"
            "    return operation()\n"
            "def delayed(operation):\n"
            "    return lambda: operation()\n"
            "async def scheduled(operation):\n"
            "    return await to_thread(operation)\n"
            "@decorator\n"
            "def decorated(operation):\n"
            "    return operation()\n"
            "def generator(operation):\n"
            "    return operation((yield))\n"
            "def shadowed_result(operation, catching):\n"
            "    return raised(catching(OSError)(operation)())\n"
            "def shadowed_unwrap(operation, raised):\n"
            "    return raised(catching(OSError)(operation)())\n"
            "def returned_callback(operation):\n"
            "    return raised(catching(OSError)(operation))\n"
        ),
        callers=(
            "from pathlib import Path\n"
            "from os import walk\n"
            "from asyncio import create_subprocess_exec\n"
            "from subprocess import run as launch\n"
            "from .forward import direct, delayed, scheduled, decorated, generator\n"
            "from .forward import shadowed_result, shadowed_unwrap, returned_callback\n"
            "from asyncio import to_thread\n"
            "def controls(path: Path, unknown, launch):\n"
            "    direct(path.as_posix)\n"
            "    direct(unknown.read_bytes)\n"
            "    direct(path.walk)\n"
            "    direct(walk)\n"
            "    direct(create_subprocess_exec)\n"
            "    direct(path.glob)\n"
            "    direct(list)\n"
            "    direct(launch)\n"
            "    direct(operation=path.read_bytes)\n"
            "    direct(*(path.read_bytes,))\n"
            "    delayed(path.read_bytes)\n"
            "    scheduled(path.read_bytes)\n"
            "    decorated(path.read_bytes)\n"
            "    generator(path.read_bytes)\n"
            "    shadowed_result(path.read_bytes, dict)\n"
            "    shadowed_unwrap(path.read_bytes, dict)\n"
            "    returned_callback(path.read_bytes)\n"
            "    to_thread(path.read_bytes)\n"
            "def fake(path: Path, direct):\n"
            "    direct(path.read_bytes)\n"
            "async def async_body(path: Path):\n"
            "    direct(path.read_bytes)\n"
        ),
    )

    assert not findings


def test_findings_leave_successful_report_status(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "src/sample/local.py": (
                "def call(operation):\n"
                "    return operation()\n"
                "def load():\n"
                "    return call(input)\n"
            ),
        }),
    )

    assert report(project) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith(
        "src/sample/local.py:4:12: immediate-io-callback"
    )
    assert not captured.err
