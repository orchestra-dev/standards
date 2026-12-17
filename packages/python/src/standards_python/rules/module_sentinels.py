from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Call,
    ClassDef,
    FunctionDef,
    iter_child_nodes,
)
from typing import Final
lazy from ast import AST
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import MODULE_OBJECT_SENTINEL
from standards_python.rules.source import Finding, guided_finding

SENTINEL_GUIDANCE: Final = Guided(
    note=(
        'define `MISSING: Final = sentinel("MISSING")` at module level'
        " and compare with `is`"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    MODULE_OBJECT_SENTINEL: SENTINEL_GUIDANCE,
})


def findings(node: AST, *, kinds: SymbolKinds) -> Iterator[Finding]:
    match node:
        case Assign(value=value) | AnnAssign(value=value):
            match value:
                case Call() if (
                    (not value.args)
                    and (not value.keywords)
                    and (factory := kinds.resolve(value.func))
                    and (
                        (factory.module, factory.name) == ("builtins", "object")
                    )
                ):
                    yield guided_finding(
                        node,
                        rule=MODULE_OBJECT_SENTINEL,
                        message=(
                            "A module sentinel made with `object()` loses its identity"
                            " when copied to a worker process and back"
                        ),
                        guide=SENTINEL_GUIDANCE,
                    )
                case _:
                    pass
        case ClassDef() | FunctionDef() | AsyncFunctionDef():
            pass
        case _:
            for child in iter_child_nodes(node):
                yield from findings(child, kinds=kinds)
