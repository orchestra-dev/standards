from ast import AST, Import, ImportFrom, Module, parse, stmt, walk
from pathlib import PurePosixPath
from typing import final, override
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList
from std.record import record, stateful
from std.result import catching

from checks.base.modules import ModuleName, module_name


@final
@record
class ModuleSource:
    module: ModuleName


@final
@record
class PackageSource:
    module: ModuleName


type Source = ModuleSource | PackageSource


@catching(SyntaxError)
def parsed_module(text: str, *, filename: str = "<unknown>") -> Module:
    return parse(text, filename=filename)


def source(path: PurePosixPath) -> Source:
    file = path.with_suffix("")
    package = file.name == "__init__"
    match parts := (file.parent if package else file).parts:
        case ("src", *inside):
            module = FrozenList(inside)
        case _:
            module = FrozenList(parts)
    name = ModuleName(parts=module)
    return PackageSource(module=name) if package else ModuleSource(module=name)


def resolve(node: ImportFrom, *, origin: Source) -> ModuleName:
    named = module_name(node.module or "")
    if node.level == 0:
        return named
    return origin.module.parent(
        node.level - 1 if isinstance(origin, PackageSource) else node.level,
    ).child(named)


@final
@stateful
class ImportStatement:
    statement: stmt
    module: ModuleName
    members: FrozenList[ModuleName]

    def _values(self) -> FrozenList[object]:
        return FrozenList((self.statement, self.module, self.members))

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
