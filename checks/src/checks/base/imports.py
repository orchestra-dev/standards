from ast import AST, Import, ImportFrom, Module, stmt, walk
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import final, override
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList
from std.record import record, stateful

from checks.base.modules import ModuleName, module_name
from checks.base.values import posix


class ModuleKind(Enum):
    MODULE = auto()
    PACKAGE = auto()


@final
@record
class Source:
    module: ModuleName
    kind: ModuleKind = ModuleKind.MODULE


def source(path: str) -> Source:
    file = PurePosixPath(posix(path)).with_suffix("")
    package = file.name == "__init__"
    match parts := (file.parent if package else file).parts:
        case ("src", *inside):
            module = FrozenList(inside)
        case _:
            module = FrozenList(parts)
    return Source(
        module=ModuleName(parts=module),
        kind=ModuleKind.PACKAGE if package else ModuleKind.MODULE,
    )


def resolve(node: ImportFrom, *, origin: Source) -> ModuleName:
    named = module_name(node.module or "")
    if node.level == 0:
        return named
    return origin.module.parent(
        node.level - 1 if origin.kind is ModuleKind.PACKAGE else node.level,
    ).child(named)


@final
@stateful
class ImportStatement:
    statement: stmt
    module: ModuleName
    members: FrozenList[ModuleName]

    def _values(self) -> tuple[object, ...]:
        return (self.statement, self.module, self.members)

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, ImportStatement):
            return self._values() == other._values()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._values())


def statements(
    nodes: Iterable[AST],
    *,
    origin: Source,
) -> Iterator[ImportStatement]:
    for node in nodes:
        match node:
            case Import():
                yield from (
                    ImportStatement(
                        statement=node,
                        module=module_name(alias.name),
                        members=FrozenList(),
                    )
                    for alias in node.names
                )
            case ImportFrom():
                module = resolve(node, origin=origin)
                members = FrozenList(
                    module.child(module_name(alias.name))
                    for alias in node.names
                )
                yield ImportStatement(
                    statement=node,
                    module=module,
                    members=members,
                )
            case _:
                pass


def imported(tree: Module, *, origin: Source) -> Iterator[ImportStatement]:
    return statements(FrozenList(walk(tree)), origin=origin)
