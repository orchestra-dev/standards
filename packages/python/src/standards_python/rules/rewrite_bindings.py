from ast import (
    Attribute,
    Call,
    Constant,
    Expr,
    Import,
    ImportFrom,
    List,
    ListComp,
    Name,
    ParamSpec,
    Subscript,
    TypeVar,
    TypeVarTuple,
    walk,
)
from enum import Enum, auto
from itertools import takewhile
from typing import Final, final
lazy from ast import AST, Module, expr, stmt
lazy from collections.abc import Iterator

from checks.base.imports import parsed_module
from std.codec import Utf8
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Ok
lazy from std.collections import OrderedSequence, OrderedSet

from standards_python.rules.collection_calls import SEQUENCES_AND_SETS
from standards_python.rules.data_index import reference
from standards_python.rules.vendor_literals import (
    IMMUTABLE_LITERALS,
    calls,
    source_position,
    unbound_names,
)
lazy from standards_python.rules.data_index import Bindings

DECLARATIONS: Final = "declarations-are-final"
CONSTRUCTORS: Final = "immutable-constructors"
TUPLES: Final = "variadic-tuple"
TYPING: Final = "Final"
COLLECTION: Final = "FrozenList"
TARGETS: Final = FrozenOrderedDict.of({
    TYPING: "typing",
    COLLECTION: "std.collections",
})
REQUIRES: Final = FrozenOrderedDict.of({
    DECLARATIONS: TYPING,
    CONSTRUCTORS: COLLECTION,
    IMMUTABLE_LITERALS: COLLECTION,
    TUPLES: COLLECTION,
})
CONVERTS: Final = FrozenOrderedDict.of({CONSTRUCTORS: "list", TUPLES: "tuple"})


class Binding(Enum):
    IMPORTED = auto()
    AVAILABLE = auto()
    OCCUPIED = auto()


@final
@record
class Plan:
    prefix: int
    names: FrozenOrderedDict[str, Binding]
    bound: FrozenOrderedSet[str]
    nested: FrozenOrderedSet[tuple[int, int]]

    def target(self, rule: str, *, site: tuple[int, int]) -> str | None:
        if rule != DECLARATIONS and site in self.nested:
            return None
        target = REQUIRES.get(rule)
        if target is None or self.names.get(target) is Binding.OCCUPIED:
            return None
        constructor = CONVERTS.get(rule)
        return (
            target
            if constructor is None or constructor not in self.bound
            else None
        )

    def completed(self, text: bytes, *, used: OrderedSet[str]) -> bytes:
        newline = b"\r\n" if b"\r\n" in text else b"\n"
        added = b"".join(
            f"from {module} import {name}".encode() + newline
            for name, module in TARGETS.items()
            if name in used and self.names.get(name) is Binding.AVAILABLE
        )
        return text[: self.prefix] + added + text[self.prefix :]


def future_or_string(node: stmt) -> bool:
    match node:
        case (
            ImportFrom(module="__future__", level=0)
            | Expr(value=Constant(value=str()))
        ):
            return True
        case _:
            return False


def header_row(row: bytes) -> bool:
    return not row.strip() or row.lstrip().startswith(b"#")


def offset(tree: Module, *, text: bytes) -> int | None:
    match leading := FrozenList.of(takewhile(future_or_string, tree.body)):
        case [*_, last]:
            line = last.end_lineno
            if line is None or any(
                node not in leading and node.lineno == line
                for node in tree.body
            ):
                return None
            return sum(
                len(row) for row in text.splitlines(keepends=True)[:line]
            )
        case _:
            header = takewhile(header_row, text.splitlines(keepends=True))
            return sum(map(len, header))


def bindings(node: AST) -> Iterator[str]:
    match node:
        case (
            TypeVar(name=name) | ParamSpec(name=name) | TypeVarTuple(name=name)
        ):
            yield name
        case _:
            yield from unbound_names(node)


def top_import(node: stmt) -> bool:
    return future_or_string(node) or isinstance(node, Import | ImportFrom)


def binding(
    nodes: OrderedSequence[AST],
    *,
    direct: OrderedSet[stmt],
    name: str,
    module: str,
) -> Binding:
    match FrozenList.of(node for node in nodes if name in bindings(node)):
        case [ImportFrom(module=owner, level=0) as one] if (
            owner == module
            and one in direct
            and any(
                item.name == name and (item.asname or name) == name
                for item in one.names
            )
        ):
            return Binding.IMPORTED
        case [] if not any(
            reserved(node, name=name, module=module) for node in nodes
        ):
            return Binding.AVAILABLE
        case _:
            return Binding.OCCUPIED


def reserved(node: AST, *, name: str, module: str) -> bool:
    match node:
        case Name(id=key):
            return key == name
        case ImportFrom(module=origin, level=0):
            return origin == module and any(
                item.name == name for item in node.names
            )
        case _:
            return False


SEQUENCES: Final = FrozenOrderedSet.of(
    f"{module}.{name}" for module, name in SEQUENCES_AND_SETS
)


def converting(call: Call, *, scope: Bindings) -> bool:
    match call.func:
        case Attribute(value=owner, attr="of"):
            factory = owner.value if isinstance(owner, Subscript) else owner
            return reference(factory, bindings=scope) in SEQUENCES
        case Name(id=name):
            return name in CONVERTS.values()
        case _:
            return False


def conversions(tree: Module) -> Iterator[expr]:
    for call, scope in calls(tree):
        if not converting(call, scope=scope):
            continue
        match call:
            case Call(args=[List() | ListComp() as display], keywords=[]):
                yield call.func
                yield display
            case Call(args=[Call() as inner], keywords=[]) if converting(
                inner, scope=scope
            ):
                yield call.func
                yield inner.func
            case _:
                pass


def plan(text: bytes) -> Plan | None:
    match Utf8.parse(text):
        case Ok(value):
            pass
        case _:
            return None
    match parsed_module(value):
        case Ok(tree):
            pass
        case _:
            return None
    nodes = FrozenList.of(walk(tree))
    bound = FrozenOrderedSet.of(
        name for node in nodes for name in bindings(node)
    )
    prefix = offset(tree, text=text)
    if "*" in bound or prefix is None:
        return None
    direct = FrozenOrderedSet.of(takewhile(top_import, tree.body))
    lines = FrozenList.of(text.splitlines())
    return Plan(
        nested=FrozenOrderedSet.of(
            source_position(node.lineno, node.col_offset, lines=lines)
            for node in conversions(tree)
        ),
        prefix=prefix,
        bound=bound,
        names=FrozenOrderedDict.of_pairs(
            (name, binding(nodes, direct=direct, name=name, module=module))
            for name, module in TARGETS.items()
        ),
    )
