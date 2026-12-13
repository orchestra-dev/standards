from collections.abc import Mapping, Sequence
from typing import Final

from librarian.core.holds import Aspect, CheckRun, Read
from librarian.core.keys import CheckName, Scope, Tool, Version
from librarian.core.selection import Exactly
from librarian.core.tree import File, RepoPath, file_tree, parse_path
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from checks.runtime.overreach import Gated, Own, Parent, overreached


def ok_path(text: str) -> RepoPath:
    found = parse_path(text)
    assert isinstance(found, RepoPath)
    return found


SOURCE: Final = ok_path("src/a.py")
STAMP: Final = ok_path("checks/src/checks/judge.py")
TREE: Final = file_tree(FrozenList((SOURCE, STAMP)))


def read_of(path: RepoPath) -> Read:
    found = TREE.file(path)
    assert isinstance(found, File)
    return Read(selection=Exactly(file=found), aspect=Aspect.BODY)


def touched(read: Read) -> FrozenOrderedSet[RepoPath]:
    match read.selection:
        case Exactly(file=file):
            return FrozenOrderedSet((file.path,))
        case _:
            return FrozenOrderedSet()


OWN_READ: Final = read_of(SOURCE)
STAMP_READ: Final = read_of(STAMP)
RUFF: Final = Tool("RUFF")
STANDARDS: Final = Tool("checks")


def gated_unit(*, pins: Mapping[Tool, Version], reads: Sequence[Read]) -> Gated:
    return Gated(
        unit="python lint src/a.py",
        run=CheckRun(
            check=CheckName("python lint"),
            scope=Scope(path=SOURCE, part=None),
            pins=FrozenOrderedDict(pins),
        ),
        reads=FrozenList(reads),
        own=Own(
            reads=FrozenOrderedSet((OWN_READ,)), tools=FrozenOrderedSet((RUFF,))
        ),
    )


def parent(*paths: RepoPath, ruff: str = "1") -> Parent:
    return Parent(
        paths=FrozenOrderedSet(paths),
        pins=FrozenOrderedDict({RUFF: Version(ruff)}),
    )


PINS: Final = FrozenOrderedDict({RUFF: Version("1")})
STAMPED: Final = FrozenOrderedDict({**PINS, STANDARDS: Version("abc")})


def test_a_global_stamp_moving_a_unit_fails_naming_the_unit_and_stamp() -> None:
    found = overreached(
        gated_unit(pins=STAMPED, reads=FrozenList((OWN_READ,))),
        parent=parent(),
        touched=touched,
    )

    assert found is not None
    assert found.startswith("python lint src/a.py: its key moved")
    assert "pin checks" in found


def test_a_stamped_read_moving_a_unit_fails_naming_what_it_read() -> None:
    found = overreached(
        gated_unit(pins=PINS, reads=FrozenList((OWN_READ, STAMP_READ))),
        parent=parent(STAMP),
        touched=touched,
    )

    assert found is not None
    assert f"a read of {STAMP}" in found


def test_a_unit_whose_own_reading_moved_passes_whatever_else_moved() -> None:
    assert (
        overreached(
            gated_unit(pins=STAMPED, reads=FrozenList((OWN_READ, STAMP_READ))),
            parent=parent(SOURCE, STAMP),
            touched=touched,
        )
        is None
    )


def test_a_bump_of_a_tool_the_check_runs_is_its_own_reading() -> None:
    assert (
        overreached(
            gated_unit(pins=STAMPED, reads=FrozenList((OWN_READ,))),
            parent=parent(ruff="0"),
            touched=touched,
        )
        is None
    )


def test_a_unit_with_only_its_own_inputs_never_fails() -> None:
    assert (
        overreached(
            gated_unit(pins=PINS, reads=FrozenList((OWN_READ,))),
            parent=parent(STAMP),
            touched=touched,
        )
        is None
    )
