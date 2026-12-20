from dataclasses import asdict
from json import dumps
from typing import Final

lazy from checks.plan.host import Write
lazy from checks.plan.stream import CheckLine, RunResult

COMPACT: Final = (",", ":")


def emit(
    write: Write,
    *,
    record: CheckLine | RunResult,
) -> None:
    _ = write(f"{dumps(asdict(record), separators=COMPACT, default=str)}\n")
