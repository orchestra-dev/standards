from ast import AsyncFunctionDef, Call, Constant, FunctionDef, Module, walk
from typing import Final, final
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from std.collections import FrozenOrderedSet
from std.record import record
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.std_chains import (
    bound_steps,
    location,
    pipeline_input,
    result_value,
)

BOOL_POSITIONAL_TYPE: Final = "FBT001"
BOOL_POSITIONAL_VALUE: Final = "FBT003"
CONTEXTUAL: Final = FrozenOrderedSet((
    BOOL_POSITIONAL_TYPE,
    BOOL_POSITIONAL_VALUE,
))


@final
@record
class Site:
    code: str
    position: tuple[int, int]


def allowed(
    tree: Module,
    *,
    kinds: SymbolKinds,
    file: PurePath,
) -> Iterator[Site]:
    bound = bound_steps(tree, kinds=kinds, file=file)
    for node in walk(tree):
        match node:
            case FunctionDef() | AsyncFunctionDef() if (
                location(node) in bound
            ) and (item := pipeline_input(node)):
                yield Site(
                    code=BOOL_POSITIONAL_TYPE,
                    position=(item.lineno, item.col_offset),
                )
            case Call() if result_value(node.func, kinds=kinds):
                yield from (
                    Site(
                        code=BOOL_POSITIONAL_VALUE,
                        position=(argument.lineno, argument.col_offset),
                    )
                    for argument in node.args
                    if isinstance(argument, Constant)
                    and isinstance(argument.value, bool)
                )
            case _:
                pass
