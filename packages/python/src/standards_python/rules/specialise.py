from ast import AnnAssign, Call, ClassDef, Name, Subscript, walk
from typing import Final
lazy from ast import Module
lazy from collections.abc import Iterator

from checks.base.exceptions import RULES
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import SPECIALISE_THE_CALL
from standards_python.rules.source import Finding
from standards_python.rules.type_applications import type_application

GUIDANCE: Final = FrozenOrderedDict.of({
    SPECIALISE_THE_CALL: Guided(
        note="drop the annotation and specialise the call: `nothing = Jump[range](found=(), resume=0)`",
        topic=Topic.TYPES,
    ),
})


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    class_members = FrozenOrderedSet.of(
        member
        for node in walk(tree)
        if isinstance(node, ClassDef)
        for member in node.body
    )
    for node in walk(tree):
        match node:
            case AnnAssign(
                target=Name(),
                annotation=Subscript() as annotation,
                value=Call(func=callee),
            ) if node not in class_members:
                base = type_application(annotation, kinds=kinds)
                if base is None or base != kinds.resolve(callee):
                    continue
                yield Finding(
                    item=UNNAMED,
                    line=node.lineno,
                    column=node.col_offset,
                    code=RULES,
                    scope=SPECIALISE_THE_CALL,
                    message=(
                        "an annotation on the binding gives a generic class"
                        " its type argument, which belongs on the call"
                    ),
                )
            case _:
                pass
