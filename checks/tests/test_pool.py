from contextlib import ExitStack
lazy from pathlib import Path

import pytest
from standards_testkit.fakes import Spy

from checks.runtime.pool import PAUSE, cores, granted


def test_two_runs_started_together_share_a_pool_of_two(tmp_path: Path) -> None:
    seen = Spy[tuple[int, float]]()
    with ExitStack() as first:
        held = first.enter_context(granted(tmp_path, wanted=None, size=2))

        def waited(seconds: float) -> None:
            seen.record((held, seconds))
            first.close()

        with granted(tmp_path, wanted=None, size=2, pause=waited) as second:
            assert second == 2
    assert seen.seen() == ((2, PAUSE),)


def test_a_run_takes_the_free_slots_it_wants_and_waits_for_one(
    tmp_path: Path,
) -> None:
    pauses = Spy[float]()

    def waited(seconds: float) -> None:
        pauses.record(seconds)
        if len(pauses.seen()) == 2:
            raise TimeoutError

    with (
        granted(tmp_path, wanted=1, size=3) as first,
        granted(tmp_path, wanted=None, size=3) as rest,
    ):
        assert (first, rest) == (1, 2)
        with (
            pytest.raises(TimeoutError),
            granted(tmp_path, wanted=1, size=3, pause=waited),
        ):
            pass
    assert pauses.seen() == (PAUSE, PAUSE)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["0", "1", "2"]
    with granted(tmp_path, wanted=5, size=3) as again:
        assert again == 3


def test_the_pool_is_one_slot_per_core(tmp_path: Path) -> None:
    with granted(tmp_path) as jobs:
        assert jobs == cores() >= 1
