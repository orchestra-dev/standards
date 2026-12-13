from ast import AsyncFunctionDef, ClassDef, FunctionDef, Module, parse, walk
lazy from collections.abc import Mapping

from checks.base.ast_grep import Item, Position, Span
from std.collections import FrozenList
from std.result import Ok, catching

type Definition = ClassDef | FunctionDef | AsyncFunctionDef


def first_line(node: Definition) -> int:
    return min(
        (decorator.lineno for decorator in node.decorator_list),
        default=node.lineno,
    )


@catching(SyntaxError)
def parsed_module(text: str) -> Module:
    return parse(text)


def python_items(path: str, *, text: str) -> FrozenList[Item]:
    match parsed_module(text):
        case Ok(tree):
            return module_items(path, tree=tree)
        case _:
            return FrozenList()


def module_items(path: str, *, tree: Module) -> FrozenList[Item]:
    return FrozenList(
        Item(
            path=path,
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


def sources_items(sources: Mapping[str, str]) -> FrozenList[Item]:
    return FrozenList(
        item
        for path, text in sources.items()
        for item in python_items(path, text=text)
    )
