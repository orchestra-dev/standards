from ast import AnnAssign, ClassDef, walk
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
lazy from checks.base.ast_grep import Match

from standards_python.rules.drift import parsed
from standards_python.rules.source import dotted

RULE: Final = "stringly-typed-field"
TYPED_DICTS: Final = FrozenOrderedSet(
    "TypedDict", "typing.TypedDict", "typing_extensions.TypedDict"
)


def typed_dicts(text: str) -> Iterator[ClassDef]:
    return (
        node
        for node in walk(parsed(text))
        if isinstance(node, ClassDef)
        and any(dotted(base) in TYPED_DICTS for base in node.bases)
    )


def typed_dict_fields(text: str) -> OrderedSet[tuple[int, int]]:
    return FrozenOrderedSet.of(
        (field.lineno, field.col_offset)
        for node in typed_dicts(text)
        for field in node.body
        if isinstance(field, AnnAssign)
    )


def reported(
    matches: OrderedSequence[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
    shell: OrderedSet[PurePosixPath],
) -> OrderedSequence[Match]:
    paths = FrozenOrderedSet.of(
        match.path
        for match in matches
        if match.rule == RULE and match.path in shell
    )
    fields = FrozenOrderedDict.of_pairs(
        (path, typed_dict_fields(sources.get(path, ""))) for path in paths
    )
    return FrozenList.of(
        match
        for match in matches
        if match.rule != RULE
        or (match.line, match.column) not in fields.get(match.path, ())
    )
