import subprocess
from pathlib import Path
from shutil import rmtree, which
from subprocess import PIPE, STDOUT, CompletedProcess
from typing import Final
lazy from collections.abc import Mapping, Sequence

from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok, catching

from checks.plan.declaration import Finished, Invocation, Tools
from checks.plan.verdicts import NOT_STARTED
lazy from checks.plan.declaration import Command, Context, ProgramLookup

type ProcessResult = CompletedProcess[str]


def run(
    *arguments: str,
    cwd: str | None = None,
    stdin: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ProcessResult:
    return subprocess.run(
        arguments,
        input=stdin,
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        check=False,
    )


def pipe(payload: bytes, *arguments: str) -> int:
    return subprocess.run(arguments, input=payload, check=False).returncode


@catching(OSError)
def completed(invocation: Invocation) -> CompletedProcess[bytes]:
    return subprocess.run(
        invocation.argv,
        input=invocation.stdin,
        stdout=PIPE,
        stderr=STDOUT if invocation.merged else PIPE,
        cwd=invocation.cwd,
        env=invocation.env,
        check=False,
    )


def started(invocation: Invocation) -> Finished:
    match completed(invocation):
        case Ok(done):
            return finished(done)
        case failed:
            told = f"{failed.error}\n".encode()
            return (
                Finished(status=NOT_STARTED, stdout=told)
                if invocation.merged
                else Finished(status=NOT_STARTED, stderr=told)
            )


def finished(done: CompletedProcess[bytes]) -> Finished:
    return Finished(
        status=done.returncode,
        stdout=done.stdout,
        stderr=done.stderr or b"",
    )


def located(lookup: ProgramLookup) -> str | None:
    return which(lookup.program, path=lookup.environment.get("PATH"))


SUBPROCESSES: Final = Tools(run=started, locate=located)


def removed(path: str) -> None:
    rmtree(path, ignore_errors=True)


def invoked(
    context: Context,
    *,
    argv: Sequence[str],
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    merged: bool = False,
) -> Finished:
    return context.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=cwd if cwd is not None else context.project,
            env=context.environment | (env or FrozenOrderedDict[str, str]()),
            merged=merged,
        ),
    )


def kept(path: str, *, text: bytes, mode: str = "ab") -> None:
    with Path(path).open(mode) as output:
        _ = output.write(text)


def logged(tools: Tools, *, command: Command, log: str) -> int:
    done = tools.run(
        Invocation(
            argv=command.argv,
            cwd=command.cwd,
            env=command.env,
            merged=True,
        ),
    )
    kept(log, text=done.stdout, mode="wb")
    return done.status


def appended(
    context: Context,
    *,
    argv: Sequence[str],
    log: str,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    done = invoked(context, argv=argv, cwd=cwd, env=env, merged=True)
    kept(log, text=done.stdout)
    return done.status


def captured(
    context: Context,
    *,
    argv: Sequence[str],
    output: str,
    log: str,
    env: Mapping[str, str] | None = None,
) -> int:
    done = context.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=context.project,
            env=context.environment | (env or FrozenOrderedDict[str, str]()),
            output=output,
        ),
    )
    kept(output, text=done.stdout, mode="wb")
    kept(log, text=done.stderr)
    return done.status
