from functools import partial
from pathlib import Path
from shutil import rmtree, which
from subprocess import CompletedProcess
from typing import Final, Never, Protocol, assert_never, final
lazy from collections.abc import Iterable

import std.files
from std import runtime
from std.capabilities import capability
from std.collections import FrozenList, FrozenOrderedDict
from std.command import MERGED, Argv, ToFile, executed
from std.effect import Steps, do, effect
from std.result import Ok, raised
lazy from librarian.shell.process_environment import ProcessEnvironment
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.command import Exited
lazy from std.effect import Effect, Environment

from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    MergedStreams,
    OutputStreams,
    SeparateStreams,
    Tools,
)
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.adapters import scratch_directory
lazy from checks.plan.declaration import Command, Context, ProgramLookup

type ProcessResult = CompletedProcess[str]


def run(
    *arguments: str,
    cwd: str | None = None,
    stdin: str | None = None,
    env: ProcessEnvironment | None = None,
) -> ProcessResult:
    process = Argv.of(*arguments) >> executed(
        stdin=stdin,
        cwd=Path(cwd) if cwd is not None else None,
        env=FrozenOrderedDict.of_pairs(env.items())
        if env is not None
        else None,
    )
    done = raised(process > runtime.run(core_limit=1))
    return CompletedProcess(
        arguments,
        done.status,
        text_output(done.stdout),
        text_output(done.stderr),
    )


def text_output(data: bytes) -> str:
    return data.decode().replace("\r\n", "\n").replace("\r", "\n")


def denied(error: OSError, *, streams: OutputStreams) -> Finished:
    diagnostic = f"{error}\n".encode()
    match streams:
        case MergedStreams():
            return Finished(status=NOT_STARTED, stdout=diagnostic)
        case SeparateStreams():
            return Finished(status=NOT_STARTED, stderr=diagnostic)
        case _:
            assert_never(streams)


class Capture(Protocol):
    @staticmethod
    def __call__(
        argv: OrderedSequence[str],
        /,
        *,
        cwd: Path,
        env: OrderedMapping[str, str],
        stdin: bytes | None,
    ) -> Effect[Exited, OSError]: ...


class AppendLog(Protocol):
    @staticmethod
    def __call__(
        argv: OrderedSequence[str],
        /,
        *,
        cwd: Path,
        env: OrderedMapping[str, str],
        log: Path,
    ) -> Effect[Exited, OSError]: ...


def piped(
    argv: OrderedSequence[str],
    /,
    *,
    cwd: Path,
    env: OrderedMapping[str, str],
    stdin: bytes | None,
) -> Effect[Exited, OSError]:
    return Environment.provides(env).provide(
        Argv.of(*argv) >> executed(cwd=cwd, stdin=stdin)
    )


def to_log(
    argv: OrderedSequence[str],
    /,
    *,
    cwd: Path,
    env: OrderedMapping[str, str],
    log: Path,
) -> Effect[Exited, OSError]:
    return Environment.provides(env).provide(
        Argv.of(*argv)
        >> executed(
            cwd=cwd, stdout=ToFile(path=log, mode="append"), stderr=MERGED
        )
    )


@do
def merged(
    log: Path,
    *,
    invocation: Invocation,
    append: AppendLog,
) -> Steps[Finished, OSError]:
    yield from (b"" >> std.files.write(bytes) >> log)
    done = yield from append(
        invocation.argv,
        cwd=Path(invocation.cwd),
        env=invocation.env,
        log=log,
    )
    data = yield from (log >> std.files.read(bytes))
    return Finished(status=done.status, stdout=data)


@final
class CommandFolder: ...


COMMAND_FOLDER: Final = capability(CommandFolder, Path)


@do
def separate(
    invocation: Invocation,
    *,
    capture: Capture,
    stdin: bytes | None,
) -> Steps[Finished, OSError]:
    done = yield from capture(
        invocation.argv,
        cwd=Path(invocation.cwd),
        env=invocation.env,
        stdin=stdin,
    )
    if invocation.output is not None:
        yield from (
            done.stdout >> std.files.write(bytes) >> Path(invocation.output)
        )
    return Finished(status=done.status, stdout=done.stdout, stderr=done.stderr)


def spawned(
    invocation: Invocation,
    *,
    capture: Capture,
    append: AppendLog,
) -> Effect[Finished, OSError]:
    match invocation.streams:
        case MergedStreams():
            collect = partial(merged, invocation=invocation, append=append)
            if invocation.output is not None:
                return collect(Path(invocation.output))
            workspace = scratch_directory(
                invocation.env, prefix="checks-command-"
            )
            scope = COMMAND_FOLDER.built_by(workspace)
            return scope(COMMAND_FOLDER >> output_file >> collect)
        case SeparateStreams(stdin=stdin):
            return separate(invocation, capture=capture, stdin=stdin)
        case _:
            assert_never(invocation.streams)


def output_file(folder: Path) -> Path:
    return folder / "output"


def started(
    invocation: Invocation,
    *,
    capture: Capture = piped,
    append: AppendLog = to_log,
) -> Effect[Finished]:
    work = spawned(invocation, capture=capture, append=append)
    return work | partial(denied, streams=invocation.streams)


def located(lookup: ProgramLookup) -> str | None:
    return which(lookup.program, path=lookup.environment.get("PATH"))


SUBPROCESSES: Final = Tools(run=started, locate=located)


def removed(path: Path) -> None:
    rmtree(path, ignore_errors=True)


def invoked(
    context: Context,
    *,
    argv: Iterable[str],
    cwd: str | None = None,
    env: ProcessEnvironment | None = None,
    streams: OutputStreams = SEPARATE_STREAMS,
) -> Effect[Finished]:
    return context.tools.run(
        Invocation(
            argv=FrozenList.of(argv),
            cwd=cwd if cwd is not None else context.project.as_posix(),
            env=context.environment
            | FrozenOrderedDict.of_pairs(
                env.items() if env is not None else ()
            ),
            streams=streams,
        ),
    )


@effect
async def kept(
    path: Path,
    *,
    text: bytes,
    mode: std.files.WriteMode = "append",
) -> Ok[None]:
    raised(await (text >> std.files.write(bytes, mode=mode) >> path))
    return Ok(None)


@do
def logged(tools: Tools, *, command: Command, log: Path) -> Steps[int, Never]:
    done = yield from tools.run(
        Invocation(
            argv=command.argv,
            cwd=command.cwd,
            env=command.env,
            streams=MergedStreams(),
            output=str(log),
        ),
    )
    yield from kept(log, text=done.stdout, mode="truncate")
    return done.status


@do
def appended(
    context: Context,
    *,
    argv: Iterable[str],
    log: Path,
    cwd: str | None = None,
    env: ProcessEnvironment | None = None,
) -> Steps[int, Never]:
    done = yield from invoked(
        context, argv=argv, cwd=cwd, env=env, streams=MergedStreams()
    )
    yield from kept(log, text=done.stdout)
    return done.status


@do
def captured(
    context: Context,
    *,
    argv: Iterable[str],
    output: Path,
    log: Path,
    env: ProcessEnvironment | None = None,
) -> Steps[int, Never]:
    done = yield from context.tools.run(
        Invocation(
            argv=FrozenList.of(argv),
            cwd=context.project.as_posix(),
            env=context.environment
            | FrozenOrderedDict.of_pairs(
                env.items() if env is not None else ()
            ),
            output=str(output),
        ),
    )
    yield from kept(output, text=done.stdout, mode="truncate")
    yield from kept(log, text=done.stderr)
    return done.status
