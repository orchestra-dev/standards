from ast import Attribute, Call, ClassDef, FunctionDef, Name
from typing import Final
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from librarian.core.python_bindings import Defined
from librarian.core.symbol_kinds import SymbolKinds
from std.collections import FrozenOrderedSet
lazy from librarian.core.symbol_kinds import ReadModule
lazy from std.collections import OrderedSet

YAML: Final = "std.codec.Yaml"
PROTOBUF: Final = "std.codec.Protobuf"
DECODERS: Final = FrozenOrderedSet[str]((YAML, PROTOBUF))
MISSING: Final = FrozenOrderedSet[str]()


def declared(name: str, *, kinds: SymbolKinds) -> bool:
    match kinds.bound(name):
        case None:
            return False
        case fact:
            pass
    match kinds.definition(fact):
        case Defined(node=ClassDef() | FunctionDef()):
            return True
        case Defined(value=Call() | Attribute() | Name()):
            return True
        case _:
            return False


def provided(
    requested: OrderedSet[str],
    *,
    root: PurePath,
    read: ReadModule,
) -> Iterator[str]:
    return (api for api in requested if exported(api, root=root, read=read))


def exported(api: str, *, root: PurePath, read: ReadModule) -> bool:
    module, _, name = api.rpartition(".")
    source = read(module)
    return (
        source is not None
        and source.file.is_relative_to(root)
        and declared(name, kinds=SymbolKinds(source, read=read))
    )
