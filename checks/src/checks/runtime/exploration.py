from pathlib import Path
from typing import Final
lazy from collections.abc import Callable

from std.result import Err, catching

from checks.plan.budget import OverBudgetError
from checks.plan.declaration import Invocation, MergedStreams
from checks.runtime.budget import bounded
lazy from checks.plan.declaration import Command, Context, Finished
lazy from checks.plan.host import Write

BUDGET: Final = 600
EXPIRED: Final = 124
USAGE: Final = 2


def launched(
    command: Command,
    *,
    context: Context,
    log: Path,
    seconds: int,
) -> Finished:
    with bounded(seconds):
        return context.tools.run(
            Invocation(
                argv=command.argv,
                cwd=command.cwd,
                env=context.environment | command.env,
                streams=MergedStreams(),
                output=str(log),
            )
        )


@catching(OverBudgetError, OSError)
def attempted(
    context: Context,
    *,
    command: Callable[[], Command | None],
    log: Path,
    seconds: int,
) -> Finished | None:
    if planned := command():
        return launched(planned, context=context, log=log, seconds=seconds)
    return None


def run(
    context: Context,
    *,
    command: Callable[[], Command | None],
    seconds: int,
    write: Write,
) -> int:
    log = context.logs / "explore.log"
    match attempted(context, command=command, log=log, seconds=seconds):
        case Err(OverBudgetError()):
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
