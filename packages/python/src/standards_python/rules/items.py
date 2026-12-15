from ast import AsyncFunctionDef, ClassDef, FunctionDef, parse, walk
from pathlib import PurePosixPath
lazy from collections.abc import Iterator

from checks.base.ast_grep import Item, Position, Span
from std.collections import OrderedMapping

type Definition = ClassDef | FunctionDef | AsyncFunctionDef


def first_line(node: Definition) -> int:
    return min(
        (decorator.lineno for decorator in node.decorator_list),
        default=node.lineno,
    )


def python_items(path: str, *, text: str) -> Iterator[Item]:
    try:
        tree = parse(text)
    except SyntaxError:
        return iter(())
    return (
        Item(
            path=PurePosixPath(path),
            span=Span(
                start=Position(line=first_line(node), column=0),
                end=Position(
                    line=node.end_lineno or node.lineno,
                    column=node.end_col_offset or 0,
                ),
            ),
            name=node.name,
        )
        for node in walk(tree)
        if isinstance(node, ClassDef | FunctionDef | AsyncFunctionDef)
    )


def sources_items(sources: OrderedMapping[str, str]) -> Iterator[Item]:
    return (
        item
        for path, text in sources.items()
        for item in python_items(path, text=text)
    )
