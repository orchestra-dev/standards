from typing import Final
lazy from ast import Subscript

from librarian import SymbolKind
from std.collections import FrozenOrderedSet
lazy from librarian import SymbolFact, SymbolKinds

TYPE_APPLICATION_BASES: Final = FrozenOrderedSet((
    SymbolKind.CLASS,
    SymbolKind.CONTRACT,
    SymbolKind.ALIAS,
    SymbolKind.TYPE_PARAMETER,
))


def type_application(
    node: Subscript, *, kinds: SymbolKinds
) -> SymbolFact | None:
    base = kinds.resolve(node.value)
    if base is not None and base.kind in TYPE_APPLICATION_BASES:
        return base
    return None
