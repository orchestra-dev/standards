from itertools import pairwise
from typing import Final, final
lazy from collections.abc import Iterator
lazy from pathlib import PurePosixPath

from checks.base.values import Finding
from librarian.core.languages import PYTHON, parse, preorder
from std.record import record
lazy from std.collections import OrderedMapping
lazy from tree_sitter import Node

RULE: Final = "multiline-parameter-comma"


@final
@record
class Comma:
    line: int
    offset: int


def missing(parameters: Node) -> Comma | None:
    if (
        parameters.has_error
        or parameters.start_point.row == parameters.end_point.row
    ):
        return None
    last = next(
        (
            child
            for child in reversed(parameters.children)
            if child.type not in {")", "comment", "line_continuation"}
        ),
        None,
    )
    if last is None or last.type in {"(", ","}:
        return None
    return Comma(line=last.end_point.row + 1, offset=last.end_byte)


def commas(source: bytes) -> Iterator[Comma]:
    tree = parse(PYTHON, source=source)
    return (
        site
        for node in preorder(tree.root_node)
        if node.type == "parameters" and (site := missing(node)) is not None
    )


def corrected(source: bytes) -> bytes:
    positions = (site.offset for site in commas(source))
    return b",".join(
        source[start:end]
        for start, end in pairwise((0, *positions, len(source)))
    )


def findings(texts: OrderedMapping[PurePosixPath, bytes]) -> Iterator[Finding]:
    return (
        Finding(
            rule=RULE,
            path=path,
            line=site.line,
            message="End a multiline parameter list with a comma. Run `checks fix` to lay out the parameters.",
        )
        for path, source in texts.items()
        for site in commas(source)
    )
