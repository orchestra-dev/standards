from ast import (
    AnnAssign,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Compare,
    Constant,
    Dict,
    DictComp,
    GeneratorExp,
    IsNot,
    Load,
    Name,
    Subscript,
    Tuple,
    comprehension,
    expr,
    walk,
)
from typing import Final
lazy from ast import Module
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules import record_variants, std_api, validation
from standards_python.rules.catalog import COPIED_RECORD_DEFAULTS
from standards_python.rules.local_values import LocalValues
from standards_python.rules.record_fields import qualified, unsubscripted
from standards_python.rules.source import (
    Finding,
    dictionary_items,
    guided_finding,
)

GUIDE: Final = Guided(
    note=(
        "when std preserves declared defaults, pass only supplied values."
        " Omission keeps the record default. Preserve explicit zero and repeated options."
        " Return `validated(values, Schema)` from std.codec for a single synchronous check."
        " Keep `decode(Schema)` in a pipeline and retain independent configuration layers"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({COPIED_RECORD_DEFAULTS: GUIDE})
NONE: Final = FrozenOrderedSet[expr]()
TABLE: Final = "std.collections.FrozenOrderedDict"
UNSET: Final = FrozenOrderedSet("dataclasses.MISSING", "std.record.MISSING")
LISTED: Final = FrozenOrderedSet("dataclasses.fields", "std.record.fields")
COLLECTIONS: Final = FrozenOrderedSet(
    "std.collections.FrozenList", "std.collections.FrozenOrderedSet", TABLE
)


def constant(node: expr, *, owner: SymbolFact, kinds: SymbolKinds) -> bool:
    match node:
        case Constant():
            return True
        case Tuple(elts=items):
            return all(
                constant(item, owner=owner, kinds=kinds) for item in items
            )
        case Call(func=maker, args=[], keywords=[]):
            factory = unsubscripted(maker)
            return (
                qualified(kinds.resolve(factory, module=owner.module))
                in COLLECTIONS
            )
        case _:
            return False


def assignments(record: ClassDef) -> Iterator[tuple[str, expr]]:
    for item in record.body:
        match item:
            case AnnAssign(target=Name(id=name), value=expr() as value):
                yield name, value
            case _:
                pass


def defaults(owner: SymbolFact, *, kinds: SymbolKinds) -> Iterator[str]:
    record = record_variants.definition(owner, kinds=kinds)
    if record is None:
        return
    fields = FrozenOrderedDict.of_pairs(assignments(record))
    if all(
        constant(value, owner=owner, kinds=kinds) for value in fields.values()
    ):
        yield from fields


def direct(
    key: expr,
    value: expr,
    *,
    owner: SymbolFact,
    fields: OrderedSet[str],
    kinds: SymbolKinds,
) -> bool:
    match key, value:
        case Constant(value=str() as name), Attribute(
            value=Subscript(
                value=Attribute(value=record, attr="__dataclass_fields__"),
                slice=Constant(value=str() as index),
            ),
            attr="default",
        ):
            return (
                name == index
                and name in fields
                and kinds.resolve(record) == owner
            )
        case _:
            return False


def member(node: expr, *, target: str, name: str) -> bool:
    match node:
        case Attribute(value=Name(id=subject), attr=attr):
            return subject == target and attr == name
        case _:
            return False


def fixed(condition: expr, *, target: str, kinds: SymbolKinds) -> bool:
    match condition:
        case Compare(left=left, ops=[IsNot()], comparators=[right]):
            return (
                member(left, target=target, name="default")
                and qualified(kinds.resolve(right)) in UNSET
            )
        case _:
            return False


def from_fields(
    loop: comprehension,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> str | None:
    match loop:
        case comprehension(
            target=Name(id=target),
            iter=Call(func=fields, args=[record], keywords=[]),
            ifs=[guard],
            is_async=0,
        ) if (
            kinds.resolve(record) == owner
            and qualified(kinds.resolve(fields)) in LISTED
            and fixed(guard, target=target, kinds=kinds)
        ):
            return target
        case _:
            return None


def extracted(node: expr, *, values: LocalValues) -> expr:
    match node:
        case Call(
            func=Attribute(value=table, attr="of"),
            args=[Dict() as mapping],
            keywords=[],
        ) if values.target(table) == TABLE:
            return mapping
        case Call(
            func=Attribute(value=table, attr="of_pairs"),
            args=[GeneratorExp() as entries],
            keywords=[],
        ) if values.target(table) == TABLE:
            return entries
        case _:
            return node


def copied(node: expr, *, owner: SymbolFact, values: LocalValues) -> bool:
    kinds = values.kinds
    fields = FrozenOrderedSet.of(defaults(owner, kinds=kinds))
    match extracted(node, values=values):
        case _ if not fields:
            return False
        case Dict() as table:
            return (
                bool(table.keys)
                and None not in table.keys
                and all(
                    direct(key, value, owner=owner, fields=fields, kinds=kinds)
                    for key, value in dictionary_items(table)
                )
            )
        case (
            DictComp(
                key=expr() as key, value=expr() as value, generators=[loop]
            )
            | GeneratorExp(elt=Tuple(elts=[key, value]), generators=[loop])
        ):
            target = from_fields(loop, owner=owner, kinds=kinds)
            return (
                target is not None
                and member(key, target=target, name="name")
                and member(value, target=target, name="default")
            )
        case _:
            return False


def unshared(node: expr, *, tree: Module, kinds: SymbolKinds) -> bool:
    match node:
        case Name(id=name):
            owner = kinds.resolve(node)
        case _:
            return True
    return not any(
        isinstance(other, Name)
        and isinstance(other.ctx, Load)
        and other.id == name
        and other is not node
        and kinds.resolve(other) == owner
        for other in walk(tree)
    )


def arguments(node: expr, *, kinds: SymbolKinds) -> tuple[expr, expr] | None:
    match node:
        case Call(func=validator, args=[item, schema], keywords=[]) if (
            qualified(kinds.resolve(validator)) == std_api.VALIDATED
        ):
            return item, schema
        case BinOp():
            return validation.parsed(node, kinds=kinds)
        case _:
            return None


def sites(tree: Module, *, values: LocalValues) -> Iterator[expr]:
    uses = (node for node in walk(tree) if isinstance(node, Call | BinOp))
    for node in uses:
        match arguments(node, kinds=values.kinds):
            case BinOp(left=table, op=BitOr(), right=Name()), schema if (
                owner := values.kinds.resolve(schema)
            ):
                if unshared(table, tree=tree, kinds=values.kinds) and copied(
                    values.origin(table), owner=owner, values=values
                ):
                    yield node
            case _:
                pass


def issue(node: expr) -> Finding:
    return guided_finding(
        node,
        rule=COPIED_RECORD_DEFAULTS,
        message="This validation copies fixed defaults from its own record",
        guide=GUIDE,
    )
