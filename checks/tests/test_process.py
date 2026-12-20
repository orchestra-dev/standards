from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final

import std.files
from standards_testkit.fakes import ABSENT, installed
from standards_testkit.runner import read
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.command import CommandFailed, Exited
from std.effect import Effect, Steps, do, settled
from std.result import Err, Ok

from checks.plan.declaration import (
    Command,
    Finished,
    Invocation,
    SeparateStreams,
    Tools,
)
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.process import logged, started

PAYLOAD: Final = b"\xff\x00\r\n"


def capture(
    argv: OrderedSequence[str],
    /,
    *,
    cwd: Path,
    env: OrderedMapping[str, str],
    stdin: bytes | None,
) -> Effect[Exited, OSError]:
    assert cwd.is_dir()
    assert not env
    assert stdin == PAYLOAD
    program, *_ = argv
    if program == ABSENT:
        missing = FileNotFoundError(ABSENT)
        return settled(Err(missing))
    assert FrozenList(argv) == ("filter", "--raw")
    done = Exited(
        argv=FrozenList(argv), status=7, stdout=stdin, stderr=b"\x80error"
    )
    return settled(Ok(done))


def test_a_failed_tool_preserves_both_byte_streams_and_the_input(
    tmp_path: Path,
) -> None:
    invocation = Invocation(
        argv=FrozenList(("filter", "--raw")),
        env=FrozenOrderedDict(),
        cwd=str(tmp_path),
        streams=SeparateStreams(stdin=PAYLOAD),
    )
    expected = Finished(status=7, stdout=PAYLOAD, stderr=b"\x80error")
    assert started(invocation, capture=capture) == expected
    output = tmp_path / "stdout"
    writing = replace(invocation, output=str(output))
    assert started(writing, capture=capture) == expected
    assert output.read_bytes() == PAYLOAD
    missing = replace(invocation, argv=FrozenList((ABSENT,)))
    refused = started(missing, capture=capture)
    assert refused.status == NOT_STARTED
    assert ABSENT.encode() in refused.stderr
    assert not refused.stdout


@do
def append(
    argv: OrderedSequence[str],
    /,
    *,
    cwd: Path,
    env: OrderedMapping[str, str],
    log: Path,
) -> Steps[None, CommandFailed | OSError]:
    program, *_ = argv
    if program == ABSENT:
        yield from Err(FileNotFoundError(ABSENT))
    assert FrozenList(argv) == ("report",)
    assert log == cwd / "run.log"
    printed = f"{cwd}\n{env.get('A')}".encode()
    yield from (printed >> std.files.write(bytes, mode="append") >> log)
    yield from Err(CommandFailed(argv=FrozenList(argv), status=3, stderr=""))


def test_a_logged_command_writes_both_streams_to_its_log(
    tmp_path: Path,
) -> None:
    log = tmp_path / "run.log"
    _ = log.write_bytes(b"previous output\n")
    tools = Tools(run=partial(started, append=append), locate=installed)
    command = Command(
        argv=FrozenList(("report",)),
        env=FrozenOrderedDict.of({"A": "given"}),
        cwd=str(tmp_path),
    )
    assert logged(tools, command=command, log=log) == 3
    assert read(log) == f"{tmp_path}\ngiven"
    missing = replace(command, argv=FrozenList((ABSENT,)))
    assert logged(tools, command=missing, log=log) == NOT_STARTED
    assert ABSENT in read(log)
