from ast import (
    AnnAssign,
    Attribute,
    ClassDef,
    Constant,
    Module,
    Name,
    parse,
    walk,
)
from typing import final
lazy from pathlib import PurePosixPath

from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.record import record


@final
@record
class KeyedField:
    path: PurePosixPath
    line: int
    name: str


def typed_dict(node: ClassDef) -> bool:
    return any(
        (isinstance(base, Name) and base.id == "TypedDict")
        or (isinstance(base, Attribute) and base.attr == "TypedDict")
        for base in node.bases
    )


def fields(node: ClassDef) -> OrderedSet[tuple[int, str]]:
    return FrozenOrderedSet.of(
        (statement.lineno, target.id)
        for statement in node.body
        if isinstance(statement, AnnAssign)
        and isinstance(target := statement.target, Name)
    )


def key_fields(tree: Module) -> OrderedSet[tuple[int, str]]:
    return FrozenOrderedSet.of(
        field
        for node in walk(tree)
        if isinstance(node, ClassDef) and typed_dict(node)
        for field in fields(node)
    )


def strings(tree: Module) -> OrderedSet[str]:
    return FrozenOrderedSet.of(
        node.value
        for node in walk(tree)
        if isinstance(node, Constant) and isinstance(node.value, str)
    )


def keyed(
    sources: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[KeyedField]:
    trees = FrozenOrderedDict.of({
        path: parse(text) for path, text in sources.items()
    })
    named = FrozenOrderedSet.of(
        text for tree in trees.values() for text in strings(tree)
    )
    return FrozenOrderedSet.of(
        KeyedField(path=path, line=line, name=name)
        for path, tree in trees.items()
        for line, name in key_fields(tree)
        if name in named
    )
