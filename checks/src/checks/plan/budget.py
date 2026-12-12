from hashlib import sha256
from typing import Final
lazy from collections.abc import Mapping

from std.collections import FrozenList, FrozenOrderedDict

from checks.plan.results import PASSING
lazy from checks.plan.results import Status

MULTIPLE: Final = 4
FLOOR: Final = 600
CEILING: Final = 3600
HOUR: Final = 3600
MINUTE: Final = 60
LINE_SECONDS: Final = 4
OVER: Final = "over budget"


def budget_of(last: int | None, *, ceiling: int) -> int:
    if last is None:
        return ceiling
    return min(max(last * MULTIPLE, FLOOR), ceiling)


def scaled_budget(lines: int, *, jobs: int) -> int:
    return FLOOR + lines * LINE_SECONDS // max(jobs, 1)


def span(seconds: int) -> str:
    hours, rest = divmod(seconds, HOUR)
    minutes, left = divmod(rest, MINUTE)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {left:02d}s" if minutes else f"{left}s"


def over_budget(elapsed: int, *, budget: int, log: str) -> str:
    return f"{OVER}: {span(elapsed)} of {span(budget)}; log: {log}"


def place_of(origin: str, *, prefix: str, language: str) -> str:
    place = f"{origin} {prefix} {language}"
    return sha256(place.encode()).hexdigest()[:32]


def durations_of(text: str) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict(
        (name, int(seconds))
        for line in text.splitlines()
        for seconds, _, name in (line.partition("\t"),)
        if seconds.isdecimal() and name
    )


def durations_text(lasted: Mapping[str, int]) -> str:
    return "".join(f"{seconds}\t{name}\n" for name, seconds in lasted.items())


def took(
    lasted: Mapping[str, int], *, name: str, seconds: float
) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict({**lasted, name: round(seconds)})


def lasted_after(
    lasted: Mapping[str, int],
    *,
    name: str,
    seconds: float | None,
    status: Status,
) -> FrozenOrderedDict[str, int] | None:
    if seconds is None or status not in PASSING:
        return None
    return took(lasted, name=name, seconds=seconds)


def parents_of(table: str) -> FrozenOrderedDict[int, int]:
    return FrozenOrderedDict(
        (int(pid), int(parent.strip()))
        for line in table.splitlines()
        for pid, _, parent in (line.strip().partition(" "),)
        if pid.isdecimal() and parent.strip().isdecimal()
    )


def descendants(parents: Mapping[int, int], *, root: int) -> FrozenList[int]:
    return FrozenList(
        found
        for pid, parent in parents.items()
        if parent == root and pid != root
        for found in (pid, *descendants(parents, root=pid))
    )
