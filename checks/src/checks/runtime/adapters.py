from asyncio import to_thread
from typing import Never
lazy from collections.abc import Callable

from std.effect import effect
from std.result import Result, outcome


@effect
async def offload[T, E = Never](
    operation: Callable[[], T | Result[T, E]],
) -> Result[T, E]:
    return outcome(await to_thread(operation))
