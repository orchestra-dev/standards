import asyncio
from typing import Never
lazy from collections.abc import Callable

from std.effect import effect
from std.result import Result, outcome


@effect
async def offload[T, E = Never](
    operation: Callable[[], T | Result[T, E]],
) -> Result[T, E]:
    return outcome(await asyncio.to_thread(operation))
