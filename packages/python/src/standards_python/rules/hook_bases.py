from ast import AST, ClassDef, Import, ImportFrom, parse, walk
from typing import Final
lazy from collections.abc import Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
lazy from checks.base import ast_grep
lazy from std.collections import OrderedSet

from standards_python.rules.data_index import imported_module
from standards_python.rules.module_reach import package_of
from standards_python.rules.source import dotted
from standards_python.rules.vendor_calls import top_of

OWN_HOOK_BASE: Final = "own-hook-base"


def own_names(node: AST, *, package: str) -> Iterator[str]:
    match node:
        case ImportFrom(level=level, names=names) if level > 0:
            yield from (alias.asname or alias.name for alias in names)
        case ImportFrom(module=str() as module, names=names) if (
            top_of(module) == package
        ):
            yield from (alias.asname or alias.name for alias in names)
        case Import(names=names):
            yield from (
                local
                for local, module in map(imported_module, names)
                if top_of(module) == package
            )
        case _:
            pass


def own_bases(path: str, *, text: str) -> OrderedSet[tuple[int, int]]:
    tree = parse(text, filename=path)
    package = package_of(path)
    owned = FrozenOrderedSet(
        name for node in walk(tree) for name in own_names(node, package=package)
    )
    return FrozenOrderedSet(
        (base.lineno, base.col_offset)
        for node in walk(tree)
        if isinstance(node, ClassDef)
        for base in node.bases
        if top_of(dotted(base) or "") in owned
    )


def from_own_package(
    matched: OrderedSequence[ast_grep.Match],
    *,
    sources: OrderedMapping[str, str],
) -> FrozenList[ast_grep.Match]:
    hooked = FrozenOrderedSet(
        match.path for match in matched if match.rule == OWN_HOOK_BASE
    )
    owned = FrozenOrderedDict(
        (
            path,
            own_bases(path.as_posix(), text=sources.get(path.as_posix(), "")),
        )
        for path in hooked
    )
    return FrozenList(
        match
        for match in matched
        if match.rule != OWN_HOOK_BASE
        or (match.line, match.column) in owned.get(match.path, ())
    )
