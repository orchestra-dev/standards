from signal import ITIMER_REAL, SIGALRM, getitimer, getsignal, raise_signal
from typing import final

import pytest
from psutil import AccessDenied, NoSuchProcess
from standards_testkit.fakes import Spy
from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful

from checks.plan.budget import (
    CEILING,
    FLOOR,
    MUTATION_BATCH_SECONDS,
    CheckTimeoutError,
    batch_room,
    batched,
    budget_of,
    durations_of,
    durations_text,
    place_of,
    scaled_budget,
    span,
    timeout_message,
    took,
)
from checks.runtime.budget import bounded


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


def test_a_batch_holds_only_the_work_that_fits_its_room() -> None:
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


def test_a_timeout_names_its_duration_deadline_and_log() -> None:
    assert timeout_message(1300, budget=1200, log="/logs/test.log") == (
        "timed out: 21m 40s of 20m 00s; log: /logs/test.log"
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


def test_a_timeout_ends_the_check_processes() -> None:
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
        pytest.raises(CheckTimeoutError) as over,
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


def test_an_unreadable_process_tree_keeps_the_timeout() -> None:
    def inaccessible() -> FrozenList[Descendant]:
        raise PermissionError

    with (
        pytest.raises(CheckTimeoutError) as over,
        bounded(30, find=inaccessible),
    ):
        raise_signal(SIGALRM)
    assert over.value.ended == ()
    assert str(over.value) == "timed out; ended 0 processes"
