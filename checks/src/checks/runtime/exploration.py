from contextlib import nullcontext
from pathlib import Path
from typing import Final, Never

from std.effect import Effect, Steps, do
from std.result import Err, catching

from checks.plan.budget import CheckTimeoutError
from checks.plan.declaration import Invocation, MergedStreams
from checks.runtime.adapters import completed
lazy from checks.plan.declaration import Command, Context, Finished
lazy from checks.plan.host import Write
lazy from checks.runtime.budget import bounded

EXPIRED: Final = 124
USAGE: Final = 2


@do
def launched(
    command: Effect[Command | None],
    *,
    context: Context,
    log: Path,
) -> Steps[Finished | None, Never]:
    planned = yield from command
    if planned is None:
        return None
    done = yield from context.tools.run(
        Invocation(
            argv=planned.argv,
            cwd=planned.cwd,
            env=context.environment | planned.env,
            streams=MergedStreams(),
            output=str(log),
        )
    )
    return done


@catching(CheckTimeoutError, OSError)
def attempted(
    context: Context,
    *,
    command: Effect[Command | None],
    log: Path,
    seconds: int | None,
) -> Finished | None:
    with bounded(seconds) if seconds is not None else nullcontext():
        return completed(launched(command, context=context, log=log))


def run(
    context: Context,
    *,
    command: Effect[Command | None],
    seconds: int | None,
    write: Write,
) -> int:
    log = context.logs / "explore.log"
    match attempted(context, command=command, log=log, seconds=seconds):
        case Err(CheckTimeoutError()):
            _ = write(f"checks explore: {seconds}s budget expired, see {log}\n")
            return EXPIRED
        case Err(error):
            _ = write(f"checks explore: {error}\n")
            return USAGE
        case result:
            if not (done := result.value):
                _ = write("checks explore: no property runner for this part\n")
                return USAGE
    _ = write((done.stdout + done.stderr).decode(errors="replace"))
    if done.status:
        replay = "checks explore: commit any shrunk counterexample as an explicit test example."
        _ = write(f"{replay} Artifacts are under {context.logs}\n")
    return done.status
