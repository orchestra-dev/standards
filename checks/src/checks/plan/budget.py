from dataclasses import replace
from functools import partial
from hashlib import sha256
from itertools import accumulate, groupby
from typing import Final, final, override
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict
from std.record import error, record
lazy from librarian.core.verification import ScopeName
lazy from std.collections import OrderedMapping

from checks.base.values import Reason
from checks.plan.results import PASSING
from checks.plan.selection import MUTATION, TESTING
lazy from checks.base.pins import Budgets
lazy from checks.plan.results import Kind, Status

MULTIPLE: Final = 4
FLOOR: Final = 600
CEILING: Final = 3600
HOUR: Final = 3600
MINUTE: Final = 60
LINE_SECONDS: Final = 4
MUTATION_BATCH_SECONDS: Final = 900
OVER: Final = "over budget"
UNMEASURED: Final = "not measured"


@final
@error
class OverBudgetError(Exception):
    ended: FrozenList[int]

    @override
    def __str__(self) -> str:
        return f"over budget; ended {len(self.ended)} processes"


def budget_of(last: int | None, *, ceiling: int) -> int:
    if last is None:
        return ceiling
    return min(max(last * MULTIPLE, FLOOR), ceiling)


def scaled_budget(work: int, *, jobs: int) -> int:
    return FLOOR + work // max(jobs, 1)


def batch_room(ceiling: int, *, jobs: int) -> int:
    return max(min(ceiling, MUTATION_BATCH_SECONDS) - FLOOR, 0) * max(jobs, 1)


@final
@record
class BatchItem[T]:
    unit: T
    work: int
    number: int = 0


def placed[T](
    previous: BatchItem[T],
    item: BatchItem[T],
    *,
    room: int,
) -> BatchItem[T]:
    total = previous.work + item.work
    if total > room:
        return replace(item, number=previous.number + 1)
    return replace(item, number=previous.number, work=total)


def batch_number[T](item: BatchItem[T]) -> int:
    return item.number


def batched[T](
    sized: Iterable[tuple[T, int]],
    *,
    room: int,
) -> Iterator[FrozenList[T]]:
    items = (BatchItem(unit=unit, work=work) for unit, work in sized)
    placed_items = accumulate(items, partial(placed, room=room))
    for _, group in groupby(placed_items, key=batch_number):
        yield FrozenList(item.unit for item in group)


def span(seconds: int) -> str:
    hours, rest = divmod(seconds, HOUR)
    minutes, left = divmod(rest, MINUTE)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {left:02d}s" if minutes else f"{left}s"


def over_budget(elapsed: int, *, budget: int, log: str) -> str:
    return f"{OVER}: {span(elapsed)} of {span(budget)}; log: {log}"


def unit_limit(name: str, *, kind: Kind, budgets: Budgets) -> int:
    if kind == "command" or name in TESTING:
        return budgets.slow
    return budgets.mutation if name == MUTATION else budgets.fast


def measured_seconds(
    scope: ScopeName,
    *,
    reported: OrderedMapping[ScopeName, int],
    elapsed: float | None,
    units: int,
) -> float | None:
    if scope in reported:
        return reported.get(scope)
    return elapsed if units == 1 else None


def overrun(
    name: str,
    *,
    scope: ScopeName,
    elapsed: float | None,
    limit: int,
    log: str,
) -> Reason | None:
    if elapsed is None or elapsed <= limit:
        return None
    return Reason(
        text=f"{name} [{scope}] {OVER}, took {elapsed:g}s with a {limit}s limit. Log {log}",
        fix="run the check in process, narrow its inputs or split the unit",
    )


def total_time(elapsed: float, *, target: int) -> str:
    comparison = "above" if elapsed > target else "within"
    return f"{elapsed:.2f}s elapsed, {comparison} the {target}s target (report only)"


def place_of(origin: str, *, prefix: str, language: str) -> str:
    place = f"{origin} {prefix} {language}"
    return sha256(place.encode()).hexdigest()[:32]


def durations_of(text: str) -> OrderedMapping[str, int]:
    return FrozenOrderedDict(
        (name, int(seconds))
        for line in text.splitlines()
        for seconds, _, name in (line.partition("\t"),)
        if seconds.isdecimal() and name
    )


def durations_text(lasted: OrderedMapping[str, int]) -> str:
    return "".join(f"{seconds}\t{name}\n" for name, seconds in lasted.items())


def took(
    lasted: OrderedMapping[str, int],
    *,
    name: str,
    seconds: float,
) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict.of({**lasted, name: round(seconds)})


def lasted_after(
    lasted: OrderedMapping[str, int],
    *,
    name: str,
    seconds: float | None,
    status: Status,
) -> FrozenOrderedDict[str, int] | None:
    if seconds is None or status not in PASSING:
        return None
    return took(lasted, name=name, seconds=seconds)
