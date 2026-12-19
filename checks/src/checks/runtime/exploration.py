from pathlib import Path
from typing import Final
lazy from collections.abc import Callable

from checks.plan.declaration import Invocation, MergedStreams
from checks.runtime.budget import OverBudgetError, bounded
lazy from checks.plan.declaration import Command, Context, Finished

BUDGET: Final = 600
EXPIRED: Final = 124
USAGE: Final = 2


def launched(
    command: Command, *, context: Context, log: Path, seconds: int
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


def run(
    context: Context,
    *,
    command: Callable[[], Command | None],
    seconds: int,
    write: Callable[[str], object],
) -> int:
    log = context.logs / "explore.log"
    try:
        planned = command()
        if planned is None:
            _ = write("checks explore: no property runner for this part\n")
            return USAGE
        done = launched(planned, context=context, log=log, seconds=seconds)
    except OverBudgetError:
        _ = write(f"checks explore: {seconds}s budget expired, see {log}\n")
        return EXPIRED
    except OSError as error:
        _ = write(f"checks explore: {error}\n")
        return USAGE
    _ = write((done.stdout + done.stderr).decode(errors="replace"))
    if done.status:
        _ = write(
            "checks explore: commit any shrunk counterexample as an explicit"
            f" test example. Artifacts are under {context.logs}\n"
        )
    return done.status
