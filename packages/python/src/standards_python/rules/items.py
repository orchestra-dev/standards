from ast import AsyncFunctionDef, ClassDef, FunctionDef, Module, parse, walk
from pathlib import PurePosixPath
lazy from collections.abc import Iterator

from checks.base.ast_grep import Item, Position, Span
from std.collections import OrderedMapping
from std.result import Ok, catching

type Definition = ClassDef | FunctionDef | AsyncFunctionDef


def first_line(node: Definition) -> int:
    return min(
        (decorator.lineno for decorator in node.decorator_list),
        default=node.lineno,
    )


@catching(SyntaxError)
def parsed_module(text: str, *, filename: str = "<unknown>") -> Module:
    return parse(text, filename=filename)


def python_items(path: str, *, text: str) -> Iterator[Item]:
    match parsed_module(text):
        case Ok(tree):
            return module_items(path, tree=tree)
        case _:
            return iter(())


def module_items(path: str, *, tree: Module) -> Iterator[Item]:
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
