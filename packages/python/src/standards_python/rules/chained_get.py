from ast import (
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    Dict,
    FunctionDef,
    Module,
    Starred,
    Subscript,
    Tuple,
    expr,
    walk,
)
from functools import partial, reduce
from typing import Final
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined, SymbolFact
from librarian.core.symbols import SymbolKind
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSequence, OrderedSet

from standards_python.rules.catalog import CHAINED_DICT_GET
from standards_python.rules.declared_types import (
    TypeRef,
    annotation,
    value_type,
)
from standards_python.rules.record_fields import (
    NO_DECORATORS,
    arguments_of,
    qualified,
)
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "decode the nested payload into `@record`s where it enters and read"
        " named fields such as `config.section.name`. For an index with dynamic"
        " keys, declare the nested mapping's key and value types and use a"
        " typed mapping as the fallback"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({CHAINED_DICT_GET: GUIDE})
MAPPINGS: Final = FrozenOrderedSet((
    "builtins.dict",
    "collections.abc.Mapping",
    "collections.abc.MutableMapping",
    "typing.Mapping",
    "typing.MutableMapping",
    "std.collections.FrozenOrderedDict",
    "std.collections.OrderedMapping",
))
UNKNOWN: Final = FrozenOrderedSet((
    "builtins.object",
    "typing.Any",
    "typing_extensions.Any",
))
NO_TYPES: Final = FrozenOrderedSet[expr]()


def declared(
    ref: TypeRef,
    *,
    kinds: SymbolKinds,
    seen: OrderedSet[expr] = NO_TYPES,
) -> bool:
    resolved = annotation(ref, kinds=kinds)
    if resolved is None or resolved.expression in seen:
        return False
    expanded = seen | FrozenOrderedSet((resolved.expression,))
    match resolved.expression:
        case Constant(value=None):
            return True
        case BinOp(left=left, op=BitOr(), right=right):
            return all(
                declared(resolved.child(element), kinds=kinds, seen=expanded)
                for element in (left, right)
            )
        case _:
            return named_type(resolved, kinds=kinds, seen=expanded)


def named_type(
    ref: TypeRef,
    *,
    kinds: SymbolKinds,
    seen: OrderedSet[expr],
) -> bool:
    match ref.symbol(kinds=kinds):
        case (
            SymbolFact(
                kind=SymbolKind.CLASS
                | SymbolKind.CONTRACT
                | SymbolKind.TYPE_PARAMETER
            ) as fact
        ):
            name = qualified(fact)
        case _:
            return False
    if name in UNKNOWN:
        return False
    match ref.expression:
        case Subscript(slice=Tuple(elts=[item, Constant(value=tail)])) if (
            name == "builtins.tuple" and tail is Ellipsis
        ):
            return declared(ref.child(item), kinds=kinds, seen=seen)
        case Subscript() as applied:
            return all(
                declared(ref.child(element), kinds=kinds, seen=seen)
                for element in arguments_of(applied)
            )
        case _:
            return name not in MAPPINGS


def lookup_value(ref: TypeRef | None, *, kinds: SymbolKinds) -> TypeRef | None:
    if ref is None or qualified(ref.symbol(kinds=kinds)) not in MAPPINGS:
        return None
    match ref.expression:
        case Subscript(slice=Tuple(elts=[key, value])) if declared(
            ref.child(key), kinds=kinds
        ):
            return annotation(ref.child(value), kinds=kinds)
        case _:
            return None


def get_receiver(node: expr) -> expr | None:
    match node:
        case Call(func=Attribute(value=receiver, attr="get")) if (
            node.args or node.keywords
        ):
            return receiver
        case _:
            return None


def has_mapping_arguments(call: Call) -> bool:
    match call.args:
        case [_] | [_, _]:
            return not call.keywords and not any(
                isinstance(argument, Starred) for argument in call.args
            )
        case _:
            return False


def unrelated(ref: TypeRef | None, *, kinds: SymbolKinds) -> bool:
    if ref is None:
        return False
    fact = ref.symbol(kinds=kinds)
    if fact is None or qualified(fact) in MAPPINGS:
        return False
    match kinds.definition(fact):
        case Defined(node=ClassDef(bases=[], keywords=[], body=body)):
            return any(
                isinstance(method, FunctionDef | AsyncFunctionDef)
                and method.name == "get"
                for method in body
            )
        case _:
            return False


def defaults(
    call: Call,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> Iterator[TypeRef | None]:
    match call.args:
        case [_, Dict(keys=[]) | Constant(value=None)]:
            pass
        case [_, fallback]:
            yield value_type(fallback, kinds=kinds, decorators=decorators)
        case _:
            pass


def accesses(node: expr) -> Iterator[Call]:
    match node:
        case Call() if receiver := get_receiver(node):
            yield node
            yield from accesses(receiver)
        case _:
            return


def typed_index(
    calls: OrderedSequence[Call],
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> bool:
    first = next(reversed(calls))
    receiver = get_receiver(first)
    if receiver is None:
        return False
    outer_map = value_type(receiver, kinds=kinds, decorators=decorators)
    return unrelated(outer_map, kinds=kinds) or declared_chain(
        calls, mapping=outer_map, kinds=kinds, decorators=decorators
    )


def declared_chain(
    calls: OrderedSequence[Call],
    *,
    mapping: TypeRef | None,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> bool:
    keys = (next(iter(access.args)) for access in calls)
    if not all(map(has_mapping_arguments, calls)) or all(
        isinstance(key, Constant) for key in keys
    ):
        return False
    (_, *inner) = calls
    leaves = reduce(
        partial(through_lookup, kinds=kinds, decorators=decorators),
        reversed(inner),
        FrozenList((mapping,)),
    )
    return all(
        value is not None and declared(value, kinds=kinds)
        for value in (lookup_value(leaf, kinds=kinds) for leaf in leaves)
    )


def through_lookup(
    mappings: OrderedSequence[TypeRef | None],
    call: Call,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> FrozenList[TypeRef | None]:
    return FrozenList((
        *(lookup_value(mapping, kinds=kinds) for mapping in mappings),
        *defaults(call, kinds=kinds, decorators=decorators),
    ))


def head_gets(tree: Module) -> Iterator[Call]:
    for node in walk(tree):
        match node:
            case Call() if isinstance(receiver := get_receiver(node), Call):
                if get_receiver(receiver) is not None:
                    yield node
            case _:
                pass


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str] = NO_DECORATORS,
) -> Iterator[Finding]:
    calls = FrozenList(head_gets(tree))
    continued = FrozenOrderedSet(get_receiver(call) for call in calls)
    for call in calls:
        if call in continued:
            continue
        chain = FrozenList(accesses(call))
        if not typed_index(chain, kinds=kinds, decorators=decorators):
            yield guided_finding(
                call,
                rule=CHAINED_DICT_GET,
                message="chained get calls obscure the payload's shape",
                guide=GUIDE,
            )
