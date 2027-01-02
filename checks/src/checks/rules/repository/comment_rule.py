import re
from functools import partial
from itertools import groupby, takewhile
from typing import Final
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from std.collections import OrderedSequence

from checks.base.exceptions import COMMENT, Issue
lazy from checks.base.comments import Comment, Source

RESHAPE: Final = (
    "fix: name, type or restructure the code so it needs none,"
    " or, if it explains what we can't reshape, a `comment` exception with"
    " its reason"
)
LICENCE: Final = re.compile(r"SPDX-License-Identifier|Copyright")


def run_start(pair: tuple[int, Comment]) -> int:
    index, comment = pair
    return comment.line - index


def blocks(found: Iterable[Comment]) -> Iterator[FrozenList[Comment]]:
    for _, run in groupby(enumerate(found), run_start):
        yield FrozenList.of(comment for _, comment in run)


def opens_file(
    lines: OrderedSequence[str],
    *,
    block: OrderedSequence[Comment],
) -> bool:
    first = next(iter(block))
    return all(
        not line.strip() or (number == 0 and line.startswith("#!"))
        for number, line in enumerate(lines[: first.line - 1])
    )


def is_whole_line(comment: Comment, *, line: str) -> bool:
    if comment.kind == "docstring":
        return False
    lines = comment.text.splitlines()
    first = next(iter(lines)).strip()
    return line.strip() == first


def whole_line(comment: Comment, *, numbered: OrderedMapping[int, str]) -> bool:
    match numbered.get(comment.line):
        case None:
            return False
        case line:
            return is_whole_line(comment, line=line)


def licence(
    text: str,
    *,
    found: OrderedSequence[Comment],
) -> FrozenList[Comment]:
    lines = FrozenList.of(text.splitlines())
    if not found:
        return FrozenList()
    first = next(blocks(found))
    if not opens_file(lines, block=first):
        return FrozenList()
    numbered = FrozenOrderedDict.of_pairs(enumerate(lines, 1))
    standalone = partial(whole_line, numbered=numbered)
    header = FrozenList.of(takewhile(standalone, first))
    named = any(LICENCE.search(comment.text) for comment in header)
    return header if named else FrozenList()


def reshaped(comment: Comment, *, documentation: str) -> str:
    if comment.kind in {"doc", "docstring"}:
        return f"{documentation}; {RESHAPE}"
    return f"comment; {RESHAPE}"


def file_issues(
    file: str,
    *,
    source: Source,
    kept: Iterable[Comment],
    failures: OrderedMapping[Comment, str],
) -> Iterator[Issue]:
    allowed = FrozenOrderedSet(
        *licence(source.text, found=source.comments), *kept
    )
    yield from (
        Issue(location=f"{file}:{comment.line}", message=message, rule=COMMENT)
        for comment, message in failures.items()
        if comment not in allowed
    )
