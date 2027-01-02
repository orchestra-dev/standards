from asyncio import Event, Queue, wait_for
from functools import partial
from pathlib import Path
from typing import Final, Never

import std.files
from standards_testkit.fakes import ABSENT, installed
from standards_testkit.runner import read
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.command import Exited
from std.effect import Effect, Scope, Steps, do, effect, settled
from std.record import amend, to
from std.result import Err, Ok, value

from checks.plan.declaration import (
    Command,
    Finished,
    Invocation,
    MergedStreams,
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
    assert FrozenList.of(argv) == ("filter", "--raw")
    done = Exited(
        argv=FrozenList.of(argv), status=7, stdout=stdin, stderr=b"\x80error"
    )
    return settled(Ok(done))


def test_a_failed_tool_preserves_both_byte_streams_and_the_input(
    tmp_path: Path,
) -> None:
    invocation = Invocation(
        argv=FrozenList("filter", "--raw"),
        env=FrozenOrderedDict(),
        cwd=str(tmp_path),
        streams=SeparateStreams(stdin=PAYLOAD),
    )
    expected = Finished(status=7, stdout=PAYLOAD, stderr=b"\x80error")
    assert value(started(invocation, capture=capture) > runtime.run) == expected
    output = tmp_path / "stdout"
    writing = amend(invocation, to(Invocation, output=str(output)))
    pending = started(writing, capture=capture)
    assert not output.exists()
    assert value(pending > runtime.run) == expected
    assert output.read_bytes() == PAYLOAD
    output.unlink()
    assert value(pending > runtime.run) == expected
    assert output.read_bytes() == PAYLOAD
    missing = amend(invocation, to(Invocation, argv=FrozenList(ABSENT)))
    refused = value(started(missing, capture=capture) > runtime.run)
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
) -> Steps[Exited, OSError]:
    program, *_ = argv
    if program == ABSENT:
        yield from Err(FileNotFoundError(ABSENT))
    assert FrozenList.of(argv) == ("report",)
    assert log == cwd / "run.log"
    printed = f"{cwd}\n{env.get('A')}".encode()
    yield from (printed >> std.files.write(bytes, mode="append") >> log)
    return Exited(argv=FrozenList.of(argv), status=3, stdout=b"", stderr=b"")


def test_a_logged_command_writes_both_streams_to_its_log(
    tmp_path: Path,
) -> None:
    log = tmp_path / "run.log"
    _ = log.write_bytes(b"previous output\n")
    tools = Tools(run=partial(started, append=append), locate=installed)
    command = Command(
        argv=FrozenList("report"),
        env=FrozenOrderedDict.of({"A": "given"}),
        cwd=str(tmp_path),
    )
    assert value(logged(tools, command=command, log=log) > runtime.run) == 3
    assert read(log) == f"{tmp_path}\ngiven"
    missing = amend(command, to(Command, argv=FrozenList(ABSENT)))
    assert (
        value(logged(tools, command=missing, log=log) > runtime.run)
        == NOT_STARTED
    )
    assert ABSENT in read(log)


def test_interruption_reclaims_private_command_output_before_the_next_step(
    tmp_path: Path,
) -> None:
    paths = Queue[Path]()
    waiting = Event()

    @effect
    async def hold(
        argv: OrderedSequence[str],
        /,
        *,
        cwd: Path,
        env: OrderedMapping[str, str],
        log: Path,
    ) -> Ok[Exited]:
        assert FrozenList.of(argv) == ("watch",)
        assert cwd == tmp_path
        assert env.get("TMPDIR") == str(tmp_path)
        await paths.put(log)
        _ = await waiting.wait()
        return Ok(
            Exited(argv=FrozenList.of(argv), status=0, stdout=b"", stderr=b"")
        )

    @effect
    async def observed() -> Ok[Path]:
        path = await wait_for(paths.get(), timeout=5)
        return Ok(path)

    request = Invocation(
        argv=FrozenList("watch"),
        cwd=str(tmp_path),
        env=FrozenOrderedDict.of({"TMPDIR": str(tmp_path)}),
        streams=MergedStreams(),
    )

    @do
    def stopped() -> Steps[None, Never, Scope]:
        fork = yield from started(request, append=hold).forked()
        path = yield from observed()
        assert path.parent.parent == tmp_path
        assert path.is_file()
        yield from fork.interrupted()
        assert not path.parent.exists()

    assert (stopped() > runtime.run) == Ok(None)
