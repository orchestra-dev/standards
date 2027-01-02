from enum import Enum, auto
from pathlib import Path, PurePosixPath
from typing import Never

import pygit2
import pytest
from librarian.core.verification import ScopeName
from standards_testkit.fakes import Spy
from standards_testkit.runner import read, recorded, run_fake, write
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.effect import do
lazy from std.effect import Steps

from checks.base.values import (
    Failed,
    Finding,
    Passed,
    Reason,
    Verdict,
)
from checks.plan.declaration import (
    Check,
    Definition,
    PerDefinition,
)
from checks.plan.selection import Selection
from checks.plan.units import Matching, PerCase, PerMutant, Units
from tests.runner_data import (
    LIB,
    MUTATE,
    PLAN,
    TESTED,
    case_check,
    collected_module,
    committed_tests,
    is_lib_py,
    record_tests,
    recorded_tests,
    unstaged,
    write_tested,
)
lazy from checks.plan.declaration import Context


def test_a_test_pass_is_not_written_after_a_shipped_input_changes(
    work: Path,
) -> None:
    write_tested(work / "project")
    profile = work / "home" / "runtime.toml"
    unstaged(profile, text="threshold = 7\n")

    @blocking.step
    def tested(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert selected
        unstaged(profile, text="threshold = 8\n")
        return Verdict(status=Passed())

    tests = Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
        shipped=FrozenList(str(profile)),
    )
    ran = run_fake(work, fake=(tests,))
    assert ran.run.status == "error"
    assert ran.run.errors == (
        "shipped test inputs changed during the run; fix: restore them and rerun",
    )
    verify = Selection(mode="verify")
    assert run_fake(work, fake=(tests,), selection=verify).status == 1


def test_unaudited_runs_keep_executing_every_test(work: Path) -> None:
    project = work / "project"
    write_tested(project)
    given = Spy[FrozenList[str]]()
    failing = Spy[str]()
    tests = case_check(given, failing=failing)
    both = ("tests/test_a.py::test_f", "tests/test_b.py::test_g")
    assert FrozenList.of(run_fake(work, fake=(tests,)).statuses()) == (
        ("test", "tests/test_a.py::test_f", "passed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    assert run_fake(work, fake=(tests,)).status == 0
    write(project / "lib.py", text=LIB.replace("return 1", "return 10"))
    assert run_fake(work, fake=(tests,)).status == 0
    write(project / "lib.py", text=LIB.replace("return", "return -"))
    failing.record("tests/test_a.py::test_f")
    assert run_fake(work, fake=(tests,)).status == 1
    stored = run_fake(work, fake=(tests,))
    assert FrozenList.of(stored.statuses()) == (
        ("test", "tests/test_a.py::test_f", "failed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    (recalled, _) = stored.checks
    assert [each.path for each in recalled.findings] == [
        PurePosixPath("tests/test_a.py"),
    ]
    assert given.seen() == (both,) * 5
    assert not recorded(work)


def test_a_test_pytest_cannot_collect_fails_only_its_own_unit(
    work: Path,
) -> None:
    write_tested(work / "project")
    given = Spy[FrozenList[str]]()
    lost = Spy[str]()
    told = Reason(text="pytest collects no test tests/test_a.py::test_f")

    @blocking.step
    def tested(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        given.record(FrozenList.of(selected))
        return Verdict(
            status=Passed(),
            unrun=FrozenOrderedDict.of_pairs(
                (test, told) for test in selected if test in lost.seen()
            ),
        )

    tests = Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
    )
    lost.record("tests/test_a.py::test_f")
    found = run_fake(work, fake=(tests,))
    assert FrozenList.of(found.statuses()) == (
        ("test", "tests/test_a.py::test_f", "failed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    (uncollected, _) = found.of("test")
    assert uncollected.reason == told
    assert not recorded(work)
    assert FrozenList.of(run_fake(work, fake=(tests,)).statuses()) == (
        ("test", "tests/test_a.py::test_f", "failed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    assert given.seen() == (
        ("tests/test_a.py::test_f", "tests/test_b.py::test_g"),
        ("tests/test_a.py::test_f", "tests/test_b.py::test_g"),
    )


class SourceChange(Enum):
    UNCHANGED = auto()
    EDITED = auto()


@pytest.mark.parametrize(
    "change", FrozenList(SourceChange.UNCHANGED, SourceChange.EDITED)
)
def test_a_recording_alone_cannot_certify_a_pytest_run(
    work: Path,
    *,
    change: SourceChange,
) -> None:
    project = work / "project"
    source = project / "lib.py"
    write(source, text=LIB)
    write(
        project / "tests/test_a.py",
        text=TESTED.format(function="f"),
    )
    committed_tests(project)

    @do
    def tested(
        _context: Context,
        *,
        selected: OrderedSequence[str],
    ) -> Steps[Verdict, Never]:
        yield from record_tests(project, selected=selected).merged()
        if change is SourceChange.EDITED and read(source) == LIB:
            _ = source.write_text(
                LIB.replace("return 1", "return 10"), encoding="utf-8"
            )
        return Verdict(status=Passed())

    tests = Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
    )
    first = run_fake(work, fake=(tests,))
    assert FrozenList.of(first.statuses()) == (
        ("test", "tests/test_a.py::test_f", "passed"),
    )
    assert (
        "refs/notes/librarian-runs"
        in pygit2.Repository(str(project)).references
    )
    assert not recorded(work)
    repeated = run_fake(work, fake=(tests,))
    assert FrozenList.of(repeated.statuses()) == FrozenList.of(first.statuses())
    assert not recorded(work)
    assert (
        run_fake(work, fake=(tests,), selection=Selection(mode="verify")).status
        == 1
    )


def test_reported_durations_leave_unaudited_results_unrecorded(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    write(project / "tests/test_a.py", text=TESTED.format(function="f"))
    recorded_tests(project)

    @blocking.step
    def measure(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        return Verdict(
            status=Passed(),
            duration_by_scope=FrozenOrderedDict.of_pairs(
                (item.scope, 7 if item.scope == "lib.py::f" else 2)
                for item in definitions
            ),
        )

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=measure),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py))
        ),
    )
    first = run_fake(work, fake=(mutation,), selection=MUTATE)
    assert FrozenList.of(first.statuses()) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "passed"),
    )
    assert first.status == 0
    assert not recorded(work)
    second = run_fake(work, fake=(mutation,), selection=MUTATE)
    assert FrozenList.of(second.statuses()) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "passed"),
    )


def test_partial_timings_do_not_split_future_mutation_runs(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    write(project / "tests/test_a.py", text=TESTED.format(function="f"))
    recorded_tests(project)
    seen = Spy[FrozenList[str]]()

    @blocking.step
    def measure(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        seen.record(FrozenList.of(each.scope for each in definitions))
        return Verdict(
            status=Passed(),
            duration_by_scope=FrozenOrderedDict.of({ScopeName("lib.py::f"): 7})
            if len(seen.seen()) == 1
            else FrozenOrderedDict(),
        )

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=measure),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py))
        ),
    )
    for _ in range(3):
        assert FrozenList.of(
            run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
        ) == (
            ("mutation", "lib.py::f", "passed"),
            ("mutation", "lib.py::g", "passed"),
        )
    assert seen.seen() == (
        ("lib.py::f", "lib.py::g"),
        ("lib.py::f", "lib.py::g"),
        ("lib.py::f", "lib.py::g"),
    )


def test_a_covered_check_without_an_enforced_test_runner_executes_every_definition(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    for name, function in (("a", "f"), ("b", "g")):
        write(
            project / f"tests/test_{name}.py",
            text=TESTED.format(function=function),
        )
    recorded_tests(project)
    given = Spy[FrozenList[str]]()
    failing = Spy[str]()

    @blocking.step
    def mutated(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        given.record(FrozenList.of(each.scope for each in definitions))
        found = FrozenList.of(
            Finding(
                rule="mutation",
                message="survived",
                path=PurePosixPath(each.path),
                line=each.first,
            )
            for each in definitions
            if each.scope in failing.seen()
        )
        return Verdict(status=Failed() if found else Passed(), findings=found)

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=mutated),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(
                by="test",
                files=Matching(wanted=is_lib_py),
            ),
        ),
    )
    failing.record("lib.py::f")
    assert FrozenList.of(
        run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
    ) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "passed"),
    )
    assert FrozenList.of(
        run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
    ) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "passed"),
    )
    write(project / "lib.py", text=LIB.replace("return 1", "return 10"))
    assert run_fake(work, fake=(mutation,), selection=MUTATE).status == 1
    write(project / "lib.py", text=LIB.replace("return 2", "return 20"))
    assert run_fake(work, fake=(mutation,), selection=MUTATE).status == 1
    assert given.seen() == (("lib.py::f", "lib.py::g"),) * 4
    assert not recorded(work)


def test_an_empty_test_selection_can_run_and_verify(work: Path) -> None:
    given = Spy[FrozenList[str]]()
    tests = case_check(given, failing=Spy[str]())
    assert run_fake(work, fake=(tests,)).status == 0
    assert run_fake(work, fake=(tests,), selection=PLAN).status == 0
    assert not given.seen()
