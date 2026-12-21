from signal import ITIMER_REAL, SIGALRM, getitimer, getsignal, raise_signal
from typing import final

import pytest
from librarian.core.verification import ScopeName
from psutil import AccessDenied, NoSuchProcess
from standards_testkit.fakes import Spy
from standards_testkit.helpers import PINS
from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful

from checks.plan.budget import (
    CEILING,
    FLOOR,
    MUTATION_BATCH_SECONDS,
    OverBudgetError,
    batch_room,
    batched,
    budget_of,
    durations_of,
    durations_text,
    measured_seconds,
    over_budget,
    overrun,
    place_of,
    scaled_budget,
    span,
    took,
    total_time,
    unit_limit,
)
from checks.runtime.budget import bounded
lazy from checks.plan.results import Kind


@pytest.mark.parametrize(
    ("name", "kind", "seconds", "limit"),
    FrozenList((
        ("mutation", "check", 649, 120),
        ("typescript-fixtures", "command", 444, 300),
        ("test", "check", 301, 300),
        ("lint", "check", 181, 180),
    )),
)
def test_a_slow_unit_names_its_duration_limit_log_and_repair(
    name: str,
    kind: Kind,
    seconds: int,
    limit: int,
) -> None:
    assert unit_limit(name, kind=kind, budgets=PINS.budgets) == limit
    problem = overrun(
        name,
        scope=ScopeName("measure"),
        elapsed=seconds,
        limit=limit,
        log="/logs/suite.log",
    )
    assert problem is not None
    assert f"{name} [measure]" in problem.text
    assert f"{seconds}s" in problem.text
    assert f"{limit}s" in problem.text
    assert "/logs/suite.log" in problem.text
    assert (
        problem.fix
        == "run the check in process, narrow its inputs or split the unit"
    )


def test_a_batch_time_is_never_charged_to_each_unit() -> None:
    first, second = ScopeName("a"), ScopeName("b")
    measured = FrozenOrderedDict[ScopeName, int](((first, 15),))
    assert (
        measured_seconds(first, reported=measured, elapsed=402.0, units=2) == 15
    )
    assert (
        measured_seconds(second, reported=measured, elapsed=402.0, units=2)
        is None
    )
    assert measured_seconds(
        second, reported=measured, elapsed=402.0, units=1
    ) == pytest.approx(402.0)


def test_wall_time_is_reported_against_an_advisory_target() -> None:
    assert (
        total_time(180, target=300)
        == "180.00s elapsed, within the 300s target (report only)"
    )
    assert (
        total_time(300, target=300)
        == "300.00s elapsed, within the 300s target (report only)"
    )
    assert (
        total_time(360, target=300)
        == "360.00s elapsed, above the 300s target (report only)"
    )


def test_a_budget_is_four_times_the_last_run_within_its_bounds() -> None:
    assert budget_of(None, ceiling=CEILING) == CEILING
    assert budget_of(10, ceiling=CEILING) == FLOOR
    assert budget_of(300, ceiling=CEILING) == 1200
    assert budget_of(3000, ceiling=CEILING) == CEILING
    assert budget_of(3000, ceiling=7200) == 7200
    assert budget_of(None, ceiling=7200) == 7200


def test_a_scaled_budget_allocates_the_estimated_work_across_workers() -> None:
    assert scaled_budget(0, jobs=4) == FLOOR
    assert scaled_budget(400, jobs=1) == FLOOR + 400
    assert scaled_budget(400, jobs=4) == FLOOR + 100
    assert scaled_budget(400, jobs=0) == FLOOR + 400
    assert scaled_budget(4000, jobs=1) > CEILING


def test_a_batch_holds_only_the_work_that_fits_its_target() -> None:
    assert batch_room(CEILING, jobs=1) == 300
    assert batch_room(CEILING, jobs=4) == 1200
    assert batch_room(FLOOR, jobs=4) == 0
    assert batch_room(1, jobs=4) == 0
    room = batch_room(CEILING, jobs=1)
    assert scaled_budget(room, jobs=1) == MUTATION_BATCH_SECONDS
    assert scaled_budget(room + 1, jobs=1) > MUTATION_BATCH_SECONDS


def test_units_are_batched_in_order_within_the_room() -> None:
    sized = (("a", 400), ("b", 300), ("c", 100), ("d", 900), ("e", 1))
    assert FrozenList(batched(sized, room=750)) == (
        ("a", "b"),
        ("c",),
        ("d",),
        ("e",),
    )
    assert FrozenList(batched(sized, room=0)) == (
        ("a",),
        ("b",),
        ("c",),
        ("d",),
        ("e",),
    )
    assert FrozenList(batched(sized, room=10_000)) == (
        ("a", "b", "c", "d", "e"),
    )
    empty = FrozenList[tuple[str, int]]()
    assert FrozenList(batched(empty, room=750)) == ()


@pytest.mark.parametrize(
    ("seconds", "told"),
    FrozenList((
        (0, "0s"),
        (59, "59s"),
        (60, "1m 00s"),
        (3599, "59m 59s"),
        (3661, "1h 01m"),
    )),
)
def test_a_span_reads_as_hours_minutes_and_seconds(
    seconds: int,
    told: str,
) -> None:
    assert span(seconds) == told


def test_a_check_over_its_budget_names_its_time_budget_and_log() -> None:
    assert over_budget(1300, budget=1200, log="/logs/test.log") == (
        "over budget: 21m 40s of 20m 00s; log: /logs/test.log"
    )


def test_durations_round_trip_and_skip_malformed_lines() -> None:
    lasted = FrozenOrderedDict.of({"lint": 12, "test": 300})
    assert durations_of(durations_text(lasted)) == lasted
    assert durations_of(
        "x\tlint\n12\t\n5\tformat\n7\ta\tb\n",
    ) == FrozenOrderedDict.of({"format": 5, "a\tb": 7})
    assert took(lasted, name="lint", seconds=3.6) == FrozenOrderedDict.of({
        "lint": 4,
        "test": 300,
    })


def test_a_place_is_one_per_origin_folder_and_language() -> None:
    first = place_of("git@host:a.git", prefix="", language="python")
    assert len(first) == 32
    assert first != place_of("git@host:a.git", prefix="sub/", language="python")
    assert first != place_of("git@host:a.git", prefix="", language="rust")


@final
@stateful
class Descendant:
    pid: int
    stopped: Spy[int]
    failure: NoSuchProcess | AccessDenied | None = None

    def kill(self) -> None:
        self.stopped.record(self.pid)
        if self.failure is not None:
            raise self.failure


def test_a_check_past_its_budget_has_its_processes_ended() -> None:
    stopped = Spy[int]()
    children = FrozenList((
        Descendant(pid=1, stopped=stopped),
        Descendant(pid=2, stopped=stopped, failure=NoSuchProcess(2)),
        Descendant(pid=3, stopped=stopped, failure=AccessDenied(3)),
        Descendant(pid=4, stopped=stopped),
    ))

    def find() -> FrozenList[Descendant]:
        return children

    previous = getsignal(SIGALRM)
    with (
        pytest.raises(OverBudgetError) as over,
        bounded(30, find=find),
    ):
        raise_signal(SIGALRM)
    assert stopped.seen() == (4, 3, 2, 1)
    assert over.value.ended == (1, 2, 3, 4)
    assert getsignal(SIGALRM) == previous
    assert getitimer(ITIMER_REAL) == (0, 0)
    with bounded(30, find=find):
        remaining, _ = getitimer(ITIMER_REAL)
        assert remaining > 0
    assert stopped.seen() == (4, 3, 2, 1)
    assert getsignal(SIGALRM) == previous
    assert getitimer(ITIMER_REAL) == (0, 0)


def test_an_unreadable_process_tree_keeps_the_budget_failure() -> None:
    def inaccessible() -> FrozenList[Descendant]:
        raise PermissionError

    with pytest.raises(OverBudgetError) as over, bounded(30, find=inaccessible):
        raise_signal(SIGALRM)
    assert over.value.ended == ()
    assert str(over.value) == "over budget; ended 0 processes"
