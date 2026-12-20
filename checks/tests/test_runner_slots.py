from pathlib import Path

from standards_testkit.fakes import Spy
from standards_testkit.runner import run_fake
from std.collections import FrozenList
from std.effect import settled
from std.result import Ok

from checks.base.values import Passed, Verdict
from checks.plan.declaration import (
    Check,
    CheckOptions,
    CheckWork,
    JobAllocation,
    Whole,
)
from checks.runtime import pool
lazy from checks.plan.declaration import Context


def test_a_parallel_check_is_given_its_part_slot_and_every_free_one(
    work: Path,
) -> None:
    given = Spy[int]()

    def seen(context: Context) -> CheckWork:
        given.record(context.jobs)
        return settled(Ok(Verdict(status=Passed())))

    checks = (
        Check(
            name="test",
            run=Whole(run=seen),
            options=CheckOptions(jobs=JobAllocation.SHARED),
            checkers=FrozenList(),
        ),
        Check(name="lint", run=Whole(run=seen), checkers=FrozenList()),
    )
    assert run_fake(work, fake=checks).status == 0
    assert given.seen() == (pool.cores(), 1)
    slots = work / "cache/standards/slots"
    with pool.granted(slots):
        assert (
            run_fake(
                work,
                fake=(
                    Check(
                        name="format",
                        run=Whole(run=seen),
                        options=CheckOptions(jobs=JobAllocation.SHARED),
                        checkers=FrozenList(),
                    ),
                ),
            ).status
            == 0
        )
    assert given.seen() == (pool.cores(), 1, 1)
