from ast import AsyncFunctionDef, ClassDef, FunctionDef, Module, TypeAlias, walk
lazy from collections.abc import Iterator
lazy from pathlib import PurePosixPath

from checks.base.ast_grep import Item, Position, Span
from checks.base.imports import parsed_module
from std.collections import OrderedMapping
from std.result import Ok

type Definition = ClassDef | FunctionDef | AsyncFunctionDef


def first_line(node: Definition | TypeAlias) -> int:
    match node:
        case TypeAlias():
            return node.lineno
        case _:
            pass
    return min(
        (decorator.lineno for decorator in node.decorator_list),
        default=node.lineno,
    )


def python_items(path: PurePosixPath, *, text: str) -> Iterator[Item]:
    match parsed_module(text):
        case Ok(tree):
            return module_items(path, tree=tree)
        case _:
            return iter(())


def module_items(path: PurePosixPath, *, tree: Module) -> Iterator[Item]:
    return (
        Item(
            path=path,
            span=Span(
                start=Position(line=first_line(node), column=0),
                end=Position(
                    line=node.end_lineno or node.lineno,
                    column=node.end_col_offset or 0,
                ),
            ),
            name=node.name.id if isinstance(node, TypeAlias) else node.name,
        )
        for node in walk(tree)
        if isinstance(
            node, ClassDef | FunctionDef | AsyncFunctionDef | TypeAlias
        )
    )


def sources_items(
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[Item]:
    return (
        item
        for path, text in sources.items()
        for item in python_items(path, text=text)
    )
