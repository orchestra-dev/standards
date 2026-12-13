from pathlib import PurePosixPath

import pytest
from std.collections import FrozenList

from checks.base.globs import AnyDepth, Glob, InvalidGlob, Segment, parse_glob


def test_a_glob_reads_any_depth_and_name_patterns() -> None:
    found = parse_glob("src/**/*.py")
    assert found == Glob(
        parts=FrozenList((
            Segment(pattern="src"),
            AnyDepth(),
            Segment(pattern="*.py"),
        )),
    )
    assert str(found) == "src/**/*.py"


def test_a_glob_matches_whole_paths() -> None:
    found = parse_glob("src/*.py")
    assert isinstance(found, Glob)
    assert found.matches(PurePosixPath("src/a.py"))
    assert not found.matches(PurePosixPath("src/a/b.py"))
    assert not found.matches(PurePosixPath("x/src/a.py"))


@pytest.mark.parametrize(
    ("text", "reason"),
    FrozenList((
        ("", "is empty"),
        ("/src/**", "is absolute"),
        ("src\\a.py", "holds a backslash"),
        ("src//a.py", "has an empty, `.` or `..` segment"),
        ("./src", "has an empty, `.` or `..` segment"),
        ("src/../a.py", "has an empty, `.` or `..` segment"),
        ("src/", "has an empty, `.` or `..` segment"),
    )),
)
def test_a_glob_refuses_paths_it_cannot_match(text: str, reason: str) -> None:
    assert parse_glob(text) == InvalidGlob(text=text, reason=reason)
