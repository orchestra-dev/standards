from pathlib import PurePosixPath

from librarian.core.keys import Key, Part, Version
from librarian.core.mutants import Killed, MutantKeys
from librarian.core.tree import ROOT, File, Language, RepoPath, Role, Segment
from librarian.core.units import (
    Check,
    NamedTest,
    Recorded,
    RuleTool,
    Tool,
    ToolName,
    Unit,
)
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.mutation import KilledBy
from checks.base.values import Finding
from checks.runtime.mutation import covered_keys, observed_fate


def named_test_unit(name: str) -> Unit:
    return Unit(
        check=Check(
            tool=Tool(name=ToolName("pytest"), version=Version("9")),
            rule=RuleTool(id="pytest"),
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
    assert one.complete
    assert two.complete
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
