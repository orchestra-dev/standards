from typing import Never
lazy from pathlib import Path

from std import runtime
from std.effect import Environment
from std.files import temp_directory
from std.result import value
lazy from std.collections import OrderedMapping
lazy from std.effect import Effect, Scope


def completed[T](work: Effect[T, Never, Scope | Environment]) -> T:
    return value(work > runtime.run(core_limit=1))


def scratch_directory(
    environment: OrderedMapping[str, str],
    *,
    prefix: str,
) -> Effect[Path, OSError, Scope]:
    return Environment.provides(environment).provide(
        temp_directory(prefix=prefix)
    )
