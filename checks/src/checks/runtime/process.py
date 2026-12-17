import subprocess
from dataclasses import replace
from pathlib import Path
from shutil import rmtree, which
from subprocess import PIPE, STDOUT, CompletedProcess
from typing import IO, Final, assert_never
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, catching
lazy from librarian.shell.process_environment import ProcessEnvironment

from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    MergedStreams,
    OutputStreams,
    Tools,
)
from checks.plan.verdicts import NOT_STARTED
lazy from checks.plan.declaration import Command, Context, ProgramLookup

type ProcessResult = CompletedProcess[str]


def run(
    *arguments: str,
    cwd: str | None = None,
    stdin: str | None = None,
    env: ProcessEnvironment | None = None,
) -> ProcessResult:
    return subprocess.run(
        arguments,
        input=stdin,
        capture_output=True,
        text=True,
        cwd=cwd,
        env=FrozenOrderedDict(env.items()) if env is not None else None,
        check=False,
    )


def pipe(payload: bytes, *arguments: str) -> int:
    return subprocess.run(arguments, input=payload, check=False).returncode


def started(invocation: Invocation) -> Finished:
    match invocation.output:
        case str() as output:
            with Path(output).open("wb") as streamed:
                done = spawned(invocation, stdout=streamed)
            return replace(done, stdout=done.stdout + Path(output).read_bytes())
        case None:
            return spawned(invocation, stdout=PIPE)
        case _:
            assert_never(invocation.output)


@catching(OSError)
def completed_process(
    invocation: Invocation, *, stdout: IO[bytes] | int
) -> CompletedProcess[bytes]:
    return subprocess.run(
        invocation.argv,
        input=invocation.stdin,
        stdout=stdout,
        stderr=STDOUT
        if isinstance(invocation.streams, MergedStreams)
        else PIPE,
        cwd=invocation.cwd,
        env=invocation.env,
        check=False,
    )


def spawned(invocation: Invocation, *, stdout: IO[bytes] | int) -> Finished:
    merged = isinstance(invocation.streams, MergedStreams)
    match completed_process(invocation, stdout=stdout):
        case Err(error):
            told = f"{error}\n".encode()
            return (
                Finished(status=NOT_STARTED, stdout=told)
                if merged
                else Finished(status=NOT_STARTED, stderr=told)
            )
        case finished:
            done = finished.value
            return Finished(
                status=done.returncode,
                stdout=done.stdout or b"",
                stderr=done.stderr or b"",
            )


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
) -> Finished:
    return context.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=cwd if cwd is not None else context.project.as_posix(),
            env=context.environment
            | FrozenOrderedDict(env.items() if env is not None else ()),
            streams=streams,
        ),
    )


def kept(path: Path, *, text: bytes, mode: str = "ab") -> None:
    with path.open(mode) as output:
        _ = output.write(text)


def logged(tools: Tools, *, command: Command, log: str) -> int:
    done = tools.run(
        Invocation(
            argv=command.argv,
            cwd=command.cwd,
            env=command.env,
            streams=MergedStreams(),
            output=log,
        ),
    )
    kept(Path(log), text=done.stdout, mode="wb")
    return done.status


def appended(
    context: Context,
    *,
    argv: Iterable[str],
    log: str,
    cwd: str | None = None,
    env: ProcessEnvironment | None = None,
) -> int:
    done = invoked(
        context, argv=argv, cwd=cwd, env=env, streams=MergedStreams()
    )
    kept(Path(log), text=done.stdout)
    return done.status


def captured(
    context: Context,
    *,
    argv: Iterable[str],
    output: str,
    log: str,
    env: ProcessEnvironment | None = None,
) -> int:
    done = context.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=context.project.as_posix(),
            env=context.environment
            | FrozenOrderedDict(env.items() if env is not None else ()),
            output=output,
        ),
    )
    kept(Path(output), text=done.stdout, mode="wb")
    kept(Path(log), text=done.stderr)
    return done.status
