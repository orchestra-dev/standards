from pathlib import PurePosixPath
from string import ascii_letters
from typing import Final
lazy from collections.abc import Iterable

import pytest
from hypothesis import example, given, strategies
from librarian.core.tree import RepoPath
from standards_testkit.strategies import IDENTIFIER
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)

from checks.base.values import (
    Outcome,
    absolute,
    listing,
    matches,
    normalized,
    posix,
    reach,
    relative,
    summarized,
    text,
)

segments: Final = strategies.lists(
    strategies.sampled_from(("a", "b", ".", "..", "")),
    max_size=6,
)


def test_defaults_are_empty() -> None:
    assert Outcome() == Outcome(
        lines=FrozenList(),
        status=0,
        writes=FrozenOrderedDict(),
    )


def test_matches_uses_full_path_globs() -> None:
    assert matches(PurePosixPath("src/a/b.py"), glob="src/**")
    assert matches(PurePosixPath("src/a.py"), glob="src/*.py")
    assert not matches(PurePosixPath("src/a/b.py"), glob="src/*.py")
    assert not matches(PurePosixPath("x/src/a.py"), glob="src/*.py")


def test_posix_and_absolute() -> None:
    assert posix("a\\b\\c") == "a/b/c"
    assert absolute("knip.json", cwd="C:\\work") == "C:/work/knip.json"
    assert absolute("C:\\x\\knip.json", cwd="/home") == "C:/x/knip.json"
    assert absolute("/etc/knip.json", cwd="/home") == "/etc/knip.json"
    assert absolute("d:/x", cwd="/home") == "d:/x"
    assert absolute("ab:/x", cwd="/home") == "/home/ab:/x"


@pytest.mark.parametrize(
    ("raw", "expected"),
    FrozenList((
        ("a/./b", "a/b"),
        ("a/b/../c", "a/c"),
        ("/a/../../b", "/b"),
        ("../a", "../a"),
        ("a/../../b", "../b"),
        ("a//b", "a/b"),
        ("C:\\x\\..\\y", "C:/y"),
        ("./a", "a"),
        ("", ""),
    )),
)
def test_normalized(raw: str, expected: str) -> None:
    assert normalized(raw) == expected


@given(strategies.from_type(RepoPath), segments)
def test_normalized_is_idempotent_and_drops_dots(
    path: RepoPath,
    parts: Iterable[str],
) -> None:
    once = normalized("/".join((*path.parts, *parts)))
    assert normalized(once) == once
    assert "." not in once.split("/")


DRIVE: Final = strategies.sampled_from(FrozenList(ascii_letters))


@given(DRIVE, IDENTIFIER)
@example("C", "a")
def test_normalized_keeps_the_drive_when_a_parent_reaches_its_root(
    drive: str,
    name: str,
) -> None:
    assert normalized(f"{drive}:/../{name}") == f"{drive}:/{name}"


def test_summarized() -> None:
    assert summarized(FrozenList()) == Outcome(
        lines=FrozenList(("All checks passed",)),
        status=0,
    )
    assert summarized(FrozenList(("a", "b"))) == Outcome(
        lines=FrozenList(("a", "b", "Found 2 issues")),
        status=1,
    )


def test_text_of_a_file_not_read_is_empty() -> None:
    assert text(FrozenOrderedDict.of({"a": "x"}), path="a") == "x"
    assert not text(FrozenOrderedDict.of({"a": "x"}), path="b")


def test_normalized_keeps_leading_parents() -> None:
    assert normalized("../../a") == "../../a"
    assert normalized("a/../../../b") == "../../b"


@pytest.mark.parametrize(
    ("raw", "found"),
    FrozenList((
        ("/work/app/a.py", "app/a.py"),
        ("app/./b/../a.py", "app/a.py"),
        ("C:\\work\\a.py", "C:/work/a.py"),
        ("/elsewhere/a.py", "/elsewhere/a.py"),
    )),
)
def test_a_path_is_made_relative_to_its_directory(
    raw: str,
    found: str,
) -> None:
    assert relative(raw, cwd="/work/") == found


def test_reach_follows_edges_and_stops_at_names_without_any() -> None:
    edges = FrozenOrderedDict.of({"a": ("b",), "b": ("c", "a")})
    reached = reach(FrozenOrderedSet(("a",)), edges=edges)
    assert reached == FrozenOrderedSet(("a", "b", "c"))
    assert reach(FrozenOrderedSet(("z",)), edges=edges) == FrozenOrderedSet((
        "z",
    ))


def test_a_listing_keeps_the_lines_that_hold_text() -> None:
    assert listing(("a", "", "b")) == Outcome(lines=FrozenList(("a", "b")))
