from dataclasses import asdict
from json import dumps
from typing import Final
lazy from collections.abc import Callable

lazy from checks.plan.stream import CheckLine, RunResult

COMPACT: Final = (",", ":")


def emit(
    write: Callable[[str], object],
    *,
    record: CheckLine | RunResult,
) -> None:
    _ = write(f"{dumps(asdict(record), separators=COMPACT, default=str)}\n")
