from ast import (
    AnnAssign,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    Dict,
    Name,
    RShift,
    Subscript,
    keyword,
    walk,
)
from itertools import combinations
from typing import Final, Literal, final
lazy from ast import Module, expr
lazy from collections.abc import Callable, Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined, SymbolFact
from librarian.core.symbols import SymbolKind
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Ok
from std.schema import camel, kebab, pascal
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules import (
    declared_types,
    record_variants,
    std_api,
    validation,
)
from standards_python.rules.catalog import SHADOWED_RECORD_VARIANT
from standards_python.rules.declared_types import TypeRef
from standards_python.rules.record_fields import (
    arguments_of,
    qualified,
    typing_form,
)
from standards_python.rules.source import (
    Finding,
    dictionary_items,
    guided_finding,
)
lazy from standards_python.rules.local_values import LocalValues

GUIDE: Final = Guided(
    note=(
        "put the more specific record first, reject unknown fields or give each"
        " variant a distinct Literal on the same wire key. Use @keyed for foreign names."
        " Keep validation free of side effects because rejected candidates can run it too."
        " Declare the constraints and let std select the variant with"
        " `text >> decode(Json(Event))` or `validated(value, Event)`"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({SHADOWED_RECORD_VARIANT: GUIDE})
CONVERSIONS: Final = FrozenOrderedDict.of({
    "std.schema.camel": camel,
    "std.schema.kebab": kebab,
    "std.schema.pascal": pascal,
})
TAG: Final = "$type"
JSON: Final = "std.codec.Json"
type Rename = Callable[[str], str]
type Unknown = Literal["ignore", "forbid"]


@final
@record
class Variant:
    name: str
    unknown: Unknown
    fields: FrozenOrderedDict[str, str]


def pairs(node: Dict) -> Iterator[tuple[str, str]]:
    for pair in dictionary_items(node):
        match pair:
            case Constant(value=str() as name), Constant(value=str() as alias):
                yield name, alias
            case _:
                return


def mapped(node: Dict) -> Rename | None:
    names = FrozenOrderedDict.of_pairs(pairs(node))
    if len(names) != len(node.keys):
        return None

    def rename(name: str) -> str:
        return names.get(name, name)

    return rename


def conversion(
    node: expr,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> Rename | None:
    match node:
        case Dict():
            return mapped(node)
        case _:
            function = kinds.resolve(node, module=owner.module)
            return CONVERSIONS.get(qualified(function))


def unknown_fields(node: expr) -> Unknown | None:
    match node:
        case Call(
            args=[],
            keywords=[keyword(arg="unknown", value=Constant(value="ignore"))],
        ):
            return "ignore"
        case Call(
            args=[],
            keywords=[keyword(arg="unknown", value=Constant(value="forbid"))],
        ):
            return "forbid"
        case Name() | Attribute() | Call(args=[], keywords=[]):
            return "forbid"
        case _:
            return None


def decorators(
    node: ClassDef,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> Iterator[tuple[str, expr]]:
    for item in node.decorator_list:
        target = item.func if isinstance(item, Call) else item
        name = qualified(kinds.resolve(target, module=owner.module))
        if name not in record_variants.FINAL:
            yield name, item


def settings(
    node: ClassDef,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> tuple[Unknown, Rename] | None:
    match FrozenList.of(decorators(node, owner=owner, kinds=kinds)):
        case [("std.record.record", shape)]:
            rename: Rename | None = str
        case [
            ("std.schema.keyed", Call(args=[key], keywords=[])),
            ("std.record.record", shape),
        ]:
            rename = conversion(key, owner=owner, kinds=kinds)
        case _:
            return None
    unknown = unknown_fields(shape)
    return (unknown, rename) if unknown and rename else None


def field_type(
    node: expr,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> str | None:
    ref = expanded(TypeRef(expression=node, owner=owner), kinds=kinds)
    if ref is None:
        return None
    fact = ref.symbol(kinds=kinds)
    match ref.expression:
        case Name() | Attribute() if qualified(fact) in validation.SCALARS:
            return qualified(fact)
        case Subscript(slice=Constant(value=(str() | int()) as text)) if (
            typing_form(fact) == "Literal"
        ):
            return f"Literal[{text!r}]"
        case _:
            return None


def required_fields(
    node: ClassDef,
    *,
    owner: SymbolFact,
    rename: Rename,
    kinds: SymbolKinds,
) -> Iterator[tuple[str, str]]:
    for item in node.body:
        match item:
            case AnnAssign(
                target=Name(id=name), annotation=annotation, value=None
            ) if meaning := field_type(annotation, owner=owner, kinds=kinds):
                yield rename(name), meaning
            case _:
                return


def variant(owner: SymbolFact, *, kinds: SymbolKinds) -> Variant | None:
    match kinds.definition(owner):
        case Defined(
            node=ClassDef(
                bases=[], keywords=[], type_params=[], col_offset=0
            ) as node
        ):
            pass
        case _:
            return None
    options = settings(node, owner=owner, kinds=kinds)
    if options is None:
        return None
    unknown, rename = options
    fields = FrozenOrderedDict.of_pairs(
        required_fields(node, owner=owner, rename=rename, kinds=kinds)
    )
    if TAG in fields or len(fields) != len(node.body):
        return None
    return Variant(name=owner.name, unknown=unknown, fields=fields)


def expanded(
    ref: TypeRef,
    *,
    kinds: SymbolKinds,
    seen: OrderedSet[SymbolFact] = declared_types.NO_ALIASES,
) -> TypeRef | None:
    match ref.expression:
        case Name() | Attribute():
            pass
        case _:
            return ref
    match ref.symbol(kinds=kinds):
        case SymbolFact(kind=SymbolKind.ALIAS) as fact:
            pass
        case _:
            return ref
    if fact in seen:
        return None
    if value := declared_types.alias_value(kinds.definition(fact)):
        return expanded(
            TypeRef(expression=value, owner=fact),
            kinds=kinds,
            seen=seen | FrozenOrderedSet(fact),
        )
    return None


def variants(
    ref: TypeRef,
    *,
    kinds: SymbolKinds,
    seen: OrderedSet[SymbolFact] = declared_types.NO_ALIASES,
) -> Iterator[Variant | None]:
    resolved = expanded(ref, kinds=kinds, seen=seen)
    if resolved is None:
        yield None
        return
    fact = resolved.symbol(kinds=kinds)
    match resolved.expression:
        case BinOp(left=left, op=BitOr(), right=right):
            choices = FrozenList(left, right)
        case Subscript() as union if typing_form(fact) == "Union":
            choices = arguments_of(union)
        case Name() | Attribute() if fact:
            yield variant(fact, kinds=kinds)
            return
        case _:
            yield None
            return
    aliases = (
        seen | FrozenOrderedSet(resolved.owner) if resolved.owner else seen
    )
    for item in choices:
        yield from variants(resolved.child(item), kinds=kinds, seen=aliases)


def payload(node: expr, *, values: LocalValues) -> expr:
    match candidate := values.origin(node):
        case Call(func=op, args=[value], keywords=[]) if (
            values.target(op) == "std.result.Ok"
        ):
            return values.origin(value)
        case _:
            return candidate


def tagged(node: expr, *, values: LocalValues) -> bool:
    match payload(node, values=values):
        case Dict(keys=keys):
            return any(
                isinstance(key, Constant) and key.value == TAG for key in keys
            )
        case Constant(value=str() as text):
            match Json.parse(text):
                case Ok({"$type": _}):
                    return True
                case _:
                    return False
        case _:
            return False


def document(node: expr, *, values: LocalValues) -> expr | None:
    match values.origin(node):
        case Call(func=codec, args=[model]) if values.target(codec) == JSON:
            return model
        case _:
            return None


def schema(node: Call | BinOp, *, values: LocalValues) -> expr | None:
    match node:
        case Call(func=op, args=[value, model], keywords=[]) if (
            values.target(op) == std_api.VALIDATED
        ):
            return None if tagged(value, values=values) else model
        case Call(
            func=Attribute(value=decoder, attr="parse"),
            args=[text],
            keywords=[],
        ):
            model = document(decoder, values=values)
            return model if model and not tagged(text, values=values) else None
        case BinOp(
            left=source,
            op=RShift(),
            right=Call(func=op, args=[target], keywords=[]),
        ) if values.target(op) == "std.codec.decode":
            if tagged(source, values=values):
                return None
            return document(target, values=values) or target
        case _:
            return None


def shadowed(model: expr, *, kinds: SymbolKinds) -> Iterator[str]:
    choices = FrozenList.of(variants(TypeRef(expression=model), kinds=kinds))
    if None in choices:
        return
    records = (item for item in choices if item is not None)
    for earlier, later in combinations(records, 2):
        if (
            earlier.unknown != "ignore"
            or not earlier.fields.keys() < later.fields.keys()
        ):
            continue
        if all(
            later.fields.get(key) == value
            for key, value in earlier.fields.items()
        ):
            lost = ", ".join(
                name for name in later.fields if name not in earlier.fields
            )
            yield f"`{earlier.name}` wins before `{later.name}` on untagged input and can discard {lost}"
            return


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Call() | BinOp() if model := schema(node, values=values):
                for message in shadowed(model, kinds=values.kinds):
                    yield guided_finding(
                        node,
                        rule=SHADOWED_RECORD_VARIANT,
                        message=message,
                        guide=GUIDE,
                    )
            case _:
                pass
