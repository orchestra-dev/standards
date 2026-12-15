from os import kill
from sys import executable

import pytest
from std.collections import FrozenList, FrozenOrderedDict

from checks.plan.budget import (
    CEILING,
    FLOOR,
    MUTATION_BATCH_SECONDS,
    batch_room,
    batched,
    budget_of,
    descendants,
    durations_of,
    durations_text,
    over_budget,
    parents_of,
    place_of,
    scaled_budget,
    span,
    took,
)
from checks.runtime.budget import OverBudgetError, bounded
from checks.runtime.process import run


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
    assert FrozenList(batched(FrozenList[tuple[str, int]](), room=750)) == ()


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


def test_the_family_of_a_process_is_its_descendants() -> None:
    parents = parents_of(
        "  1     0\n 10     1\n 11    10\n 12    11\n 20     1\nbad\n 30 x\n",
    )
    assert FrozenList(descendants(parents, root=10)) == FrozenList((11, 12))
    assert FrozenList(descendants(parents, root=1)) == FrozenList((
        10,
        11,
        12,
        20,
    ))
    assert FrozenList(descendants(parents, root=12)) == FrozenList()


def test_a_check_past_its_budget_has_its_processes_ended() -> None:
    with pytest.raises(OverBudgetError) as over, bounded(0.5):
        _ = run(executable, "-c", "import time; time.sleep(30)")
    assert over.value.ended
    for pid in over.value.ended:
        with pytest.raises(ProcessLookupError):
            kill(pid, 0)
    with bounded(30):
        assert run(executable, "-c", "pass").returncode == 0
