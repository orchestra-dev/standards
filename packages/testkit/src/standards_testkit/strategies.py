from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from checks.base.exceptions import (
    ExceptionEntry,
    ExceptionTable,
    parse_entry,
    table_path,
    trimmed,
)
from checks.base.globs import ANY_DEPTH, SEPARATOR
from checks.base.values import Finding
from hypothesis import strategies
from librarian.core.tree import RepoPath, parse_path
from std.collections import FrozenList
from std.result import Ok

SEGMENTS: Final = 4
SEGMENT: Final = strategies.text(
    strategies.characters(exclude_characters="/\\", exclude_categories=("Cs",)),
    min_size=1,
    max_size=8,
)
REPO_SEGMENT: Final = strategies.text(
    strategies.characters(exclude_categories=("Cs",)),
    min_size=1,
    max_size=8,
)
IDENTIFIER: Final = strategies.from_regex(
    r"[A-Za-z_][A-Za-z0-9_]{0,7}", fullmatch=True
)


def joined(segments: Iterable[str]) -> str:
    return SEPARATOR.join(segments)


def decoded_path(text: str) -> strategies.SearchStrategy[RepoPath]:
    match parse_path(text):
        case RepoPath() as path:
            return strategies.just(path)
        case _:
            return strategies.nothing()


def decoded_entry(
    table: ExceptionTable,
) -> strategies.SearchStrategy[ExceptionEntry]:
    match parse_entry(0, entry=table):
        case Ok(value=value):
            return strategies.just(value)
        case _:
            return strategies.nothing()


def posix_path(path: RepoPath) -> PurePosixPath:
    return PurePosixPath(str(path))


def listed(texts: Iterable[str]) -> FrozenList[str]:
    return FrozenList(texts)


def optional_list(
    items: strategies.SearchStrategy[str],
) -> strategies.SearchStrategy[FrozenList[str] | None]:
    return strategies.none() | strategies.lists(
        items, min_size=1, max_size=3
    ).map(listed)


REPO_PATHS: Final = (
    strategies
    .lists(REPO_SEGMENT, min_size=1, max_size=SEGMENTS)
    .map(joined)
    .flatmap(decoded_path)
)
PATHS: Final = (
    strategies
    .lists(SEGMENT | strategies.just(ANY_DEPTH), min_size=1, max_size=SEGMENTS)
    .map(joined)
    .map(table_path)
)
FINDINGS: Final = strategies.builds(
    Finding,
    rule=strategies.text(min_size=1, max_size=12),
    message=strategies.text(max_size=20),
    path=strategies.none() | REPO_PATHS.map(posix_path),
    line=strategies.none() | strategies.integers(min_value=1),
)
EXCEPTION_TABLES: Final = strategies.builds(
    ExceptionTable,
    path=PATHS,
    rule=strategies.text(min_size=1, max_size=12).map(trimmed),
    reason=strategies.text(min_size=1, max_size=20).map(trimmed),
    names=optional_list(
        strategies.lists(IDENTIFIER, min_size=1, max_size=3).map(".".join),
    ),
    binaries=optional_list(SEGMENT),
    dependencies=optional_list(SEGMENT),
    count=strategies.none() | strategies.integers(min_value=1),
)
EXCEPTION_ENTRIES: Final = EXCEPTION_TABLES.flatmap(decoded_entry)


def register() -> None:
    strategies.register_type_strategy(RepoPath, REPO_PATHS)
    strategies.register_type_strategy(Finding, FINDINGS)
    strategies.register_type_strategy(ExceptionEntry, EXCEPTION_ENTRIES)
