from dataclasses import replace
from pathlib import Path, PurePosixPath

from librarian.core.keys import Key, Part, Version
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
    TestCase,
    Tool,
    ToolName,
    Unit,
)
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok

from checks.base.git_index import Entry, Snapshot
from checks.base.mutation import KilledBy
from checks.base.values import Finding
from checks.runtime.mutation import (
    KeyCoverage,
    covered_keys,
    indexed_tests,
    observed_fate,
    runtime_snapshot,
    selected_test,
    snapshot_key,
)


def named_test_unit(name: str) -> Unit:
    return Unit(
        check=Check(
            tool=Tool(name=ToolName("pytest"), version=Version("9")),
            rule=RuleTool(id=RuleId("pytest")),
            config=FrozenList(),
            reach=Recorded(),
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
        kills=FrozenOrderedDict((
            (first, Key("1" * 64)),
            (second, Key("2" * 64)),
        )),
    )
    part = Part(path=ROOT)
    one = covered_keys(
        known,
        selectors=("tests/test_first.py::test_keep[case::extra]",),
        execution="stable profile",
        part=part,
    )
    two = covered_keys(
        known,
        selectors=("tests/test_second.py::test_other",),
        execution="stable profile",
        part=part,
    )
    assert one.coverage is KeyCoverage.COMPLETE
    assert two.coverage is KeyCoverage.COMPLETE
    assert one.keyed.full != two.keyed.full
    assert FrozenList(one.keyed.kills) == (first,)
    assert FrozenList(two.keyed.kills) == (second,)


def test_unkeyed_dynamic_test_blocks_only_observation_of_a_survivor() -> None:
    first = named_test_unit("test_first.py")
    known = MutantKeys(
        full=Key("f" * 64),
        kills=FrozenOrderedDict(((first, Key("1" * 64)),)),
    )
    part = Part(path=ROOT)
    killer = "tests/test_first.py::test_keep"
    found = covered_keys(
        known,
        selectors=(killer, "tests/test_dynamic.py::test_injected"),
        execution="stable profile",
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
        kills=FrozenOrderedDict(((unit, Key("1" * 64)),)),
    )
    part = Part(path=ROOT)
    current = ("tests/test_first.py::test_keep",)
    old = covered_keys(
        known,
        selectors=current,
        execution="old profile",
        part=part,
    )
    changed = covered_keys(
        known,
        selectors=current,
        execution="changed profile",
        part=part,
    )
    assert old.keyed.kills != changed.keyed.kills
    assert old.keyed.full != changed.keyed.full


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
    first_case = replace(first_file, subject=TestCase(test=symbol, case=None))
    later_case = replace(
        first_file, subject=TestCase(test=symbol, case="later")
    )
    later_file = replace(first_file, subject=replace(subject, name="later"))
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


def test_runtime_evidence_changes_with_inputs_outside_the_mutation_part() -> (
    None
):
    indirect = Entry(
        path=PurePosixPath("runtime/plugin.py"), mode="100644", blob="original"
    )
    snapshot = Snapshot(
        root=Path("/checkout"),
        prefix="part/",
        tree="unchanged-part",
        index=FrozenList(),
        worktree=FrozenList((indirect,)),
        ignored=FrozenList(),
    )
    changed = replace(
        snapshot, worktree=FrozenList((replace(indirect, blob="changed"),))
    )
    original = runtime_snapshot(Ok(snapshot))
    current = runtime_snapshot(Ok(changed))
    assert original is not None
    assert current is not None
    key = Key("1" * 64)
    assert snapshot_key(key, stamp=original) != snapshot_key(key, stamp=current)
