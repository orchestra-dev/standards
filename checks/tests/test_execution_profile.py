from pathlib import Path, PurePosixPath
from typing import Final, Never

from standards_testkit.fakes import Spy, Told
from standards_testkit.runner import indexed, recorded, run_fake, write
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.effect import Steps, do

from checks.base.values import Passed, Verdict
from checks.plan.declaration import Check, Invocation
from checks.plan.selection import Selection
from checks.plan.units import Matching, PerCase, Units
from checks.runtime import pytest_audit
lazy from checks.plan.declaration import Context

INCOMPLETE: Final = 2


def collected(path: PurePosixPath) -> bool:
    return path.name.startswith("test_")


def assert_missing_audit(result: Told) -> None:
    assert result.status == INCOMPLETE
    (test,) = result.of("test")
    assert test.status == "passed"
    (problem,) = result.run.errors
    assert test.scope in problem
    assert "needs a complete passing audit" in problem


def test_a_success_without_the_requested_read_trail_cannot_be_reused(
    tmp_path: Path,
) -> None:
    work = indexed(tmp_path)
    write(
        work / "project/tests/test_example.py",
        text="def test_example():\n    assert True\n",
    )
    requests = Spy[str]()

    @do
    def tried(
        context: Context,
        *,
        selected: OrderedSequence[str],
    ) -> Steps[Verdict, Never]:
        assert selected
        assert context.audit_pytest is not None
        finished = yield from context.audit_pytest(
            Invocation(
                argv=FrozenList(("python", "-m", "pytest")),
                cwd=str(context.project),
                env=FrozenOrderedDict(),
            )
        )
        assert finished.status == 0
        requests.record(finished.stdout.decode())
        return Verdict(status=Passed())

    check = Check(
        name="test",
        run=tried,
        units=Units(
            tool="pytest", grain=PerCase(files=Matching(wanted=collected))
        ),
        checkers=FrozenList(),
    )
    assert_missing_audit(run_fake(work, fake=(check,)))
    assert not recorded(work)
    assert (
        run_fake(work, fake=(check,), selection=Selection(mode="verify")).status
        == 1
    )
    assert run_fake(work, fake=(check,)).status == INCOMPLETE
    first, second = requests.seen()
    assert first == second
    assert first.startswith(f"python -m pytest -p {pytest_audit.PLUGIN}\n")
    recordings = FrozenList((work / "logs").glob("librarian-reads-*.json"))
    assert len(recordings) == 2
