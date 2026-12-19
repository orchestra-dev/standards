from pathlib import PurePosixPath
from typing import Final
lazy from ast import Module, Subscript
lazy from collections.abc import Callable

from librarian.core.symbols import SymbolKind
from std.collections import FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds

type IndexSymbols = Callable[[Module, PurePosixPath], SymbolKinds]

TYPE_APPLICATION_BASES: Final = FrozenOrderedSet((
    SymbolKind.CLASS,
    SymbolKind.CONTRACT,
    SymbolKind.ALIAS,
    SymbolKind.TYPE_PARAMETER,
))


def type_application(
    node: Subscript,
    *,
    kinds: SymbolKinds,
) -> SymbolFact | None:
    base = kinds.resolve(node.value)
    if base is not None and base.kind in TYPE_APPLICATION_BASES:
        return base
    return None
