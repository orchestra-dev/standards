import asyncio
from typing import Never
lazy from collections.abc import Callable

from std import runtime
from std.effect import effect
from std.result import Result, outcome, value
lazy from std.effect import Effect, Scope


def completed[T](work: Effect[T, Never, Scope]) -> T:
    return value(runtime.run(work, core_limit=1))


@effect
async def offload[T, E = Never](
    operation: Callable[[], T | Result[T, E]],
) -> Result[T, E]:
    return outcome(await asyncio.to_thread(operation))
