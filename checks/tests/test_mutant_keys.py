from pathlib import PurePosixPath

from checks.base.mutation import KilledBy
from checks.base.values import Finding
from checks.runtime.mutation import (
    KeyCoverage,
    covered_keys,
    indexed_tests,
    invocation,
    observed_fate,
    selected_test,
)
from librarian.core import units
from librarian.core.keys import Invocation, Key, Part, Version
from librarian.core.mutants import Killed, MutantKeys
from librarian.core.symbols import (
    NO_DIGEST,
    Function,
    Name,
    Position,
    QualName,
    Span,
    SymbolId,
)
from librarian.core.tree import ROOT, File, Language, RepoPath, Role, Segment
from librarian.core.units import (
    Check,
    NamedTest,
    Recorded,
    RuleId,
    RuleTool,
    Tool,
    ToolName,
    Unit,
)
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, to


def named_test_unit(name: str) -> Unit:
    return Unit(
        check=Check(
            tool=Tool(name=ToolName("pytest"), version=Version("9")),
            rule=RuleTool(id=RuleId("pytest")),
            config=FrozenList(),
            reach=Recorded(),
            invocation=Invocation(arguments=FrozenList(("pytest",))),
        ),
        subject=NamedTest(
            file=File(
                path=RepoPath(
                    parts=FrozenList((Segment("tests"), Segment(name)))
                ),
                language=Language.PYTHON,
                role=Role.TEST,
            ),
            name="*",
        ),
    )


def test_membership_uses_only_current_killers_and_changes_the_survivor_key() -> (
    None
):
    first = named_test_unit("test_first.py")
    second = named_test_unit("test_second.py")
    known = MutantKeys(
        full=Key("f" * 64),
        tests=FrozenOrderedDict((
            (first, Key("a" * 64)),
            (second, Key("b" * 64)),
        )),
        kills=FrozenOrderedDict((
            (first, Key("1" * 64)),
            (second, Key("2" * 64)),
        )),
    )
    part = Part(path=ROOT)
    audited = FrozenOrderedSet(known.tests.values())
    one = covered_keys(
        known,
        selectors=("tests/test_first.py::test_keep[case::extra]",),
        audited=audited,
        part=part,
    )
    two = covered_keys(
        known,
        selectors=("tests/test_second.py::test_other",),
        audited=audited,
        part=part,
    )
    assert one.coverage is KeyCoverage.PARTIAL
    assert two.coverage is KeyCoverage.PARTIAL
    both = covered_keys(
        known,
        selectors=(
            "tests/test_first.py::test_keep",
            "tests/test_second.py::test_other",
        ),
        audited=audited,
        part=part,
    )
    assert both.coverage is KeyCoverage.COMPLETE
    original = invocation(first, execution="same", selectors=("a", "b"))
    assert original == invocation(first, execution="same", selectors=("b", "a"))
    assert original != invocation(first, execution="same", selectors=("a",))
    assert FrozenList(one.keyed.kills) == (first,)
    assert FrozenList(two.keyed.kills) == (second,)


def test_unkeyed_dynamic_test_blocks_only_observation_of_a_survivor() -> None:
    first = named_test_unit("test_first.py")
    known = MutantKeys(
        full=Key("f" * 64),
        tests=FrozenOrderedDict(((first, Key("a" * 64)),)),
        kills=FrozenOrderedDict(((first, Key("1" * 64)),)),
    )
    part = Part(path=ROOT)
    killer = "tests/test_first.py::test_keep"
    audited = FrozenOrderedSet(known.tests.values())
    found = covered_keys(
        known,
        selectors=(killer, "tests/test_dynamic.py::test_injected"),
        audited=audited,
        part=part,
    )
    survivor = Finding(
        rule="mutation",
        message="survived",
        path=PurePosixPath("src/app.py"),
        line=2,
    )
    assert observed_fate(survivor, known=found, part=part) is None
    assert observed_fate(
        KilledBy(test=killer), known=found, part=part
    ) == Killed(by=first)


def test_a_different_execution_profile_invalidates_both_kills_and_survivors() -> (
    None
):
    unit = named_test_unit("test_first.py")
    known = MutantKeys(
        full=Key("f" * 64),
        tests=FrozenOrderedDict(((unit, Key("a" * 64)),)),
        kills=FrozenOrderedDict(((unit, Key("1" * 64)),)),
    )
    current = ("tests/test_first.py::test_keep",)
    assert invocation(unit, execution="one") != invocation(
        unit, execution="two"
    )
    assert invocation(unit, execution="one", selectors=current) != invocation(
        unit, execution="two", selectors=current
    )
    assert isinstance(
        invocation(unit, execution="one").check.invocation, Invocation
    )
    assert not covered_keys(
        known,
        selectors=current,
        audited=FrozenOrderedSet(),
        part=Part(path=ROOT),
    ).keyed.kills


def test_a_parameterized_case_takes_precedence_over_its_bracketed_test_file() -> (
    None
):
    first_file = named_test_unit("[choices].py")
    subject = first_file.subject
    assert isinstance(subject, NamedTest)
    position = Position(line=1, column=0)
    symbol = Function(
        id=SymbolId(
            path=subject.file.path,
            qualname=QualName(parts=FrozenList((Name("test_choice"),))),
        ),
        parent=None,
        span=Span(start=position, end=position),
        name_at=position,
        signature=NO_DIGEST,
        body=NO_DIGEST,
    )
    first_case = amend(
        first_file, to(Unit, subject=units.TestCase(test=symbol, case=None))
    )
    later_case = amend(
        first_file, to(Unit, subject=units.TestCase(test=symbol, case="later"))
    )
    later_file = amend(
        first_file,
        to(Unit, subject=amend(subject, to(NamedTest, name="later"))),
    )
    indexed = indexed_tests(
        (first_file, first_case, later_case, later_file), part=Part(path=ROOT)
    )
    assert (
        selected_test(
            "tests/[choices].py::test_choice[one::two]", indexed=indexed
        )
        == first_case
    )
    assert (
        selected_test("tests/[choices].py::test_choice", indexed=indexed)
        == first_case
    )
    assert (
        selected_test("tests/[choices].py::another", indexed=indexed)
        == first_file
    )


def test_only_audited_witnesses_can_kill_and_survivors_need_every_test() -> (
    None
):
    first = named_test_unit("test_first.py")
    second = named_test_unit("test_second.py")
    known = MutantKeys(
        full=Key("f" * 64),
        tests=FrozenOrderedDict((
            (first, Key("a" * 64)),
            (second, Key("b" * 64)),
        )),
        kills=FrozenOrderedDict((
            (first, Key("1" * 64)),
            (second, Key("2" * 64)),
        )),
    )
    part = Part(path=ROOT)
    one = "tests/test_first.py::test_keep"
    two = "tests/test_second.py::test_other"
    found = covered_keys(
        known,
        selectors=(one, two),
        part=part,
        audited=FrozenOrderedSet((Key("a" * 64),)),
    )
    assert found.coverage is KeyCoverage.PARTIAL
    assert observed_fate(KilledBy(test=one), known=found, part=part) == Killed(
        by=first
    )
    assert observed_fate(KilledBy(test=two), known=found, part=part) is None
    assert found.keyed.tests == FrozenOrderedDict(((first, Key("a" * 64)),))


def test_missing_membership_or_invocation_cannot_supply_an_execution() -> None:
    first = named_test_unit("test_first.py")
    unstated = amend(
        first,
        to(
            Unit, check=amend(first.check, to(Check, invocation=units.UNSTATED))
        ),
    )
    assert invocation(unstated, execution="one") == unstated
    known = MutantKeys(
        full=Key("f" * 64),
        tests=FrozenOrderedDict(((first, Key("a" * 64)),)),
        kills=FrozenOrderedDict(((first, Key("1" * 64)),)),
    )
    for selectors in (None, ()):
        audited = FrozenOrderedSet(known.tests.values())
        found = covered_keys(
            known,
            selectors=selectors,
            part=Part(path=ROOT),
            audited=audited,
        )
        assert not found.keyed.kills
        assert found.coverage is KeyCoverage.PARTIAL
