from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Sequence

from checks.base.exceptions import (
    ExceptionEntry,
    ExceptionTable,
    parse_entry,
    table_path,
    trimmed,
)
from checks.base.globs import ANY_DEPTH, SEPARATOR
from checks.base.values import Finding
from hypothesis import strategies as st
from librarian.core.tree import RepoPath, parse_path
from std.collections import FrozenList
from std.result import Ok

SEGMENTS: Final = 4
SEGMENT: Final = st.text(
    st.characters(exclude_characters="/\\", exclude_categories=("Cs",)),
    min_size=1,
    max_size=8,
)
REPO_SEGMENT: Final = st.text(
    st.characters(exclude_categories=("Cs",)),
    min_size=1,
    max_size=8,
)
IDENTIFIER: Final = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,7}", fullmatch=True)


def joined(segments: Sequence[str]) -> str:
    return SEPARATOR.join(segments)


def decoded_path(text: str) -> st.SearchStrategy[RepoPath]:
    match parse_path(text):
        case RepoPath() as path:
            return st.just(path)
        case _:
            return st.nothing()


def decoded_entry(table: ExceptionTable) -> st.SearchStrategy[ExceptionEntry]:
    match parse_entry(0, entry=table):
        case Ok(value=value):
            return st.just(value)
        case _:
            return st.nothing()


def posix_path(path: RepoPath) -> PurePosixPath:
    return PurePosixPath(str(path))


def listed(texts: Sequence[str]) -> FrozenList[str]:
    return FrozenList(texts)


def optional_list(
    items: st.SearchStrategy[str],
) -> st.SearchStrategy[FrozenList[str] | None]:
    return st.none() | st.lists(items, min_size=1, max_size=3).map(listed)


REPO_PATHS: Final = (
    st
    .lists(REPO_SEGMENT, min_size=1, max_size=SEGMENTS)
    .map(joined)
    .flatmap(decoded_path)
)
PATHS: Final = (
    st
    .lists(SEGMENT | st.just(ANY_DEPTH), min_size=1, max_size=SEGMENTS)
    .map(joined)
    .map(table_path)
)
FINDINGS: Final = st.builds(
    Finding,
    rule=st.text(min_size=1, max_size=12),
    message=st.text(max_size=20),
    path=st.none() | REPO_PATHS.map(posix_path),
    line=st.none() | st.integers(min_value=1),
)
EXCEPTION_TABLES: Final = st.builds(
    ExceptionTable,
    path=PATHS,
    rule=st.text(min_size=1, max_size=12).map(trimmed),
    reason=st.text(min_size=1, max_size=20).map(trimmed),
    names=optional_list(
        st.lists(IDENTIFIER, min_size=1, max_size=3).map(".".join),
    ),
    binaries=optional_list(SEGMENT),
    dependencies=optional_list(SEGMENT),
    count=st.none() | st.integers(min_value=1),
)
EXCEPTION_ENTRIES: Final = EXCEPTION_TABLES.flatmap(decoded_entry)


def register() -> None:
    st.register_type_strategy(RepoPath, REPO_PATHS)
    st.register_type_strategy(Finding, FINDINGS)
    st.register_type_strategy(ExceptionEntry, EXCEPTION_ENTRIES)
