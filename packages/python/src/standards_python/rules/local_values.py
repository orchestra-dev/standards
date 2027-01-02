from ast import Attribute, Call, List, Name, Subscript, Tuple, expr
from typing import final
lazy from pathlib import PurePath

from librarian.core.python_bindings import Defined
from std.collections import FrozenList
from std.record import stateful
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.record_fields import qualified


@final
@stateful
class LocalValues:
    kinds: SymbolKinds
    file: PurePath

    def target(self, node: expr) -> str:
        match node:
            case Subscript(value=callee):
                return qualified(self.kinds.resolve(callee))
            case _:
                return qualified(self.kinds.resolve(node))

    def origin(self, node: expr) -> expr:
        match node:
            case Name() if (
                fact := self.kinds.resolve(node)
            ) and fact.file == self.file:
                pass
            case _:
                return node
        match self.kinds.definition(fact):
            case Defined(value=expr() as value) if value.lineno < node.lineno:
                return value
            case _:
                return node

    def sequence(self, node: expr) -> FrozenList[expr]:
        match self.origin(node):
            case Tuple(elts=items) | List(elts=items):
                return FrozenList.of(items)
            case Call(
                func=Attribute(value=callee, attr="of"),
                args=[source],
                keywords=[],
            ) if self.target(callee) == "std.collections.FrozenList":
                return self.sequence(source)
            case Call(func=callee, args=items, keywords=[]) if (
                self.target(callee) == "std.collections.FrozenList"
            ):
                return FrozenList.of(items)
            case _:
                return FrozenList()
