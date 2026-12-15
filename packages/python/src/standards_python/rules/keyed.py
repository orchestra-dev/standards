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
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Mapping

from std.collections import FrozenOrderedDict, FrozenOrderedSet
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


def fields(node: ClassDef) -> FrozenOrderedSet[tuple[int, str]]:
    return FrozenOrderedSet(
        (statement.lineno, target.id)
        for statement in node.body
        if isinstance(statement, AnnAssign)
        and isinstance(target := statement.target, Name)
    )


def key_fields(tree: Module) -> FrozenOrderedSet[tuple[int, str]]:
    return FrozenOrderedSet(
        field
        for node in walk(tree)
        if isinstance(node, ClassDef) and typed_dict(node)
        for field in fields(node)
    )


def strings(tree: Module) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        node.value
        for node in walk(tree)
        if isinstance(node, Constant) and isinstance(node.value, str)
    )


def keyed(sources: Mapping[str, str]) -> FrozenOrderedSet[KeyedField]:
    trees = FrozenOrderedDict.of({
        path: parse(text) for path, text in sources.items()
    })
    named = FrozenOrderedSet(
        text for tree in trees.values() for text in strings(tree)
    )
    return FrozenOrderedSet(
        KeyedField(path=PurePosixPath(path), line=line, name=name)
        for path, tree in trees.items()
        for line, name in key_fields(tree)
        if name in named
    )
