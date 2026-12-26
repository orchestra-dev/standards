from ast import parse
from pathlib import PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList, OrderedSequence

from standards_python.rules.direct_io import io_judge, scanned_file

SOURCE: Final = PurePosixPath("src/worker/shell/commands.py")
PROCESS: Final = """import os
import signal as signals
import subprocess as sp
from subprocess import run as invoke, STDOUT as together
from tempfile import TemporaryFile as scratch, NamedTemporaryFile as named
from sys import stderr as diagnostics
"""


def reports(text: str) -> OrderedSequence[str]:
    tree = parse(PROCESS + text)
    judge = io_judge(tree)
    return FrozenList(
        finding.message
        for finding in scanned_file(tree, path=SOURCE, judge=judge)
    )


@pytest.mark.parametrize(
    ("options", "expected"),
    FrozenList((
        (
            "input=payload, stdout=sp.PIPE, stderr=together, check=False",
            "stdin=payload, stderr=MERGED",
        ),
        ("stderr=sp.STDOUT, stdout=sp.PIPE", "stderr=MERGED"),
        (
            "stdout=diagnostics, stderr=together",
            "stdout=PARENT_STDERR, stderr=MERGED",
        ),
        ("stderr=together", "stdout=INHERIT, stderr=MERGED"),
        ("stderr=together, stdout=sp.DEVNULL", "stdout=DISCARD, stderr=MERGED"),
        ("stdout=diagnostics, stderr=sp.PIPE", "keep the separate stderr"),
        (
            "stdout=diagnostics, stderr=None",
            "stdout=PARENT_STDERR, stderr=INHERIT",
        ),
        ("stdout=sp.DEVNULL, stderr=sp.PIPE", "DISCARD"),
        ("stdin=None, capture_output=True", "stdin=INHERIT"),
        ("capture_output=True, check=False", "Exited"),
        ("check=False, text=True", "status"),
        ("stdout=None, stderr=None, check=False", "command_status"),
        ("stdout=log, stderr=together", "ToFile"),
    )),
)
def test_routes_preserve_nonzero_status_and_raw_output(
    options: str,
    expected: str,
) -> None:
    (note,) = reports(f"def execute(): return invoke(argv, {options})")
    assert expected in note
    assert "executed" in note
    assert "OSError" in note
    assert "std pin" in note


def test_checking_the_status_keeps_failures_and_the_encoding_decision() -> None:
    (note,) = reports(
        "def start(): return sp.run(argv, text=True, capture_output=True, check=True)"
    )
    assert "CommandFailed" in note
    assert "command" in note
    assert "encoding" in note


def test_shadowed_stream_constants_do_not_prove_a_merge() -> None:
    (note,) = reports(
        "def start(together): return invoke(argv, stdout=sp.PIPE, stderr=together)"
    )
    assert "stderr=MERGED" not in note
    assert (
        reports(
            "def start(invoke, client): return invoke(argv, stderr=together), client.run(argv)"
        )
        == ()
    )
    assert (
        reports(
            "from std.command import executed, MERGED\ndef start(): return executed(argv, stderr=MERGED)"
        )
        == ()
    )


CAPTURE: Final = """async def start(argv):
    with scratch() as log:
        child = invoke(argv, stdout=log, stderr=together, check=False)
        log.seek(0)
        data = log.read()
    return child.returncode, data
"""


def test_a_private_temporary_file_is_only_a_merged_capture() -> None:
    (note,) = reports(CAPTURE)
    assert "stderr=MERGED" in note
    assert "temporary file" in note
    assert "ToFile" not in note
    for source in (
        CAPTURE.replace("log.seek(0)", "publish(log)"),
        CAPTURE.replace("scratch()", "archive()"),
        CAPTURE.replace("scratch()", "named(delete=False)"),
        CAPTURE.replace("log.read()", "other.read()"),
        CAPTURE.replace("log.read()", "log.read(1024)"),
        CAPTURE.replace("stderr=together", "stderr=sp.PIPE"),
    ):
        (other,) = reports(source)
        assert "temporary file" not in other


CANCEL: Final = """from subprocess import Popen as open_child, TimeoutExpired as Deadline
from os import killpg as end_group
def launch():
    with open_child(argv, stdout=sp.PIPE, stderr=sp.PIPE, start_new_session=True) as child:
        try:
            stdout, stderr = child.communicate(timeout=seconds)
        except Deadline:
            end_group(child.pid, signals.SIGKILL)
            child.wait()
            raise
"""


def test_foreground_group_with_a_single_command_deadline() -> None:
    (note,) = reports(CANCEL)
    assert "executed(argv, group=True).limited(seconds=seconds)" in note
    assert "TimedOut" in note
    assert "stderr=MERGED" in note
    assert ">> checked" in note
    assert "SIGKILL" in note
    assert "reaps" in note
    assert "std pin" in note


@pytest.mark.parametrize(
    ("before", "after"),
    FrozenList((
        ("child.wait()", "sibling.wait()"),
        ("child.pid", "other.pid"),
        ("child.pid", "external"),
        ("signals.SIGKILL", "signals.SIGTERM"),
        ("end_group(child", "notify(child"),
        ("timeout=seconds", "input=data"),
        ("timeout=seconds", "timeout=None"),
        ("start_new_session=True", "start_new_session=False"),
        ("except Deadline:", "except Other:"),
        ("child.wait()", "child.wait()\n            record(child.pid)"),
    )),
)
def test_only_the_owned_group_earns_group_cancellation_advice(
    before: str,
    after: str,
) -> None:
    (note,) = reports(CANCEL.replace(before, after))
    assert "group=True" not in note


ALARM: Final = """from psutil import Process as current
def execute(argv):
    signals.alarm(seconds)
    try:
        return invoke(argv, capture_output=True)
    finally:
        signals.alarm(0)
        for child in current().children(recursive=True):
            child.kill()
"""


def test_a_single_command_alarm_does_not_cover_a_whole_part() -> None:
    (note,) = reports(ALARM)
    assert "group=True" in note
    assert "descendants" in note
    for text in (
        ALARM.replace("return invoke", "other_work()\n        return invoke"),
        ALARM.replace("current()", "current(pid)"),
        ALARM.replace("alarm(seconds)", "alarm(0)"),
        ALARM.replace("child.kill()", "child.terminate()"),
        ALARM.replace("signals.alarm(0)", "unrelated()"),
    ):
        (other,) = reports(text)
        assert "group=True" not in other
