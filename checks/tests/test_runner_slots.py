from io import StringIO
from pathlib import Path

from librarian.shell.execution import Output, Workers
from standards_testkit.fakes import Spy
from standards_testkit.runner import run_fake
from std.collections import FrozenList, FrozenOrderedDict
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
    pool = Workers(folder=work / "cache/standards/slots")
    assert given.seen() == (pool.size, 1)
    limited = Check(
        name="format",
        run=Whole(run=seen),
        options=CheckOptions(jobs=JobAllocation.SHARED),
        checkers=FrozenList(),
    )

    def occupied(_stage: str, _output: Output) -> int:
        with pool.expand():
            return run_fake(work, fake=(limited,)).status

    lines = StringIO()
    statuses = pool.run(
        FrozenOrderedDict.of({"part": occupied}),
        stages=FrozenList(("full",)),
        output=Output(write=lines.write, tell=lines.write),
    )
    assert not any(statuses.values())
    assert given.seen() == (pool.size, 1, 1)
