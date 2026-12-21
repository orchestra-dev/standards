from ast import (
    AnnAssign,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    Dict,
    Name,
    Subscript,
    Tuple,
    TypeAlias,
    TypeVar,
    keyword,
    walk,
)
from itertools import takewhile
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import TOML_SCALAR_ORDER
from standards_python.rules.declared_types import alias_value
from standards_python.rules.local_values import LocalValues
from standards_python.rules.record_fields import qualified, typing_form
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "when std preserves quoted TOML strings, use `TomlTable` or `TomlValue` from std.codec"
        " for generic data. Keep frozen containers with the existing `FrozenTomlValue` in Standards."
        " Remove the extra Field ordering. Keep explicit precedence when a domain type should win"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({TOML_SCALAR_ORDER: GUIDE})
TEMPORAL: Final = FrozenOrderedSet((
    "datetime.date",
    "datetime.time",
    "datetime.datetime",
))
SCALARS: Final = TEMPORAL | FrozenOrderedSet((
    "builtins.bool",
    "builtins.int",
    "builtins.float",
    "builtins.str",
))
MAPPINGS: Final = FrozenOrderedSet((
    "builtins.dict",
    "std.collections.FrozenOrderedDict",
    "collections.abc.Mapping",
))
FIELDS: Final = FrozenOrderedSet(("pydantic.fields.Field", "pydantic.Field"))


def alternatives(node: expr) -> Iterator[expr]:
    match node:
        case BinOp(left=left, op=BitOr(), right=right):
            yield from alternatives(left)
            yield from alternatives(right)
        case _:
            yield node


def non_temporal(name: str) -> bool:
    return name not in TEMPORAL


def generic(node: expr, *, kinds: SymbolKinds) -> bool:
    owner = kinds.resolve(node)
    if owner is None:
        union = node
        module = None
    else:
        union = alias_value(kinds.definition(owner))
        module = owner.module
    match union:
        case BinOp(op=BitOr()):
            pass
        case _:
            return False
    names = FrozenList(
        qualified(kinds.resolve(leaf, module=module))
        for leaf in alternatives(union)
    )
    return (
        len(names) == len(SCALARS)
        and FrozenOrderedSet(names) == SCALARS
        and "builtins.str" in takewhile(non_temporal, names)
    )


def explicit_order(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Subscript(
            value=form,
            slice=Tuple(
                elts=[
                    scalar,
                    Call(
                        func=field,
                        args=[],
                        keywords=[
                            keyword(
                                arg="union_mode",
                                value=Constant(value="left_to_right"),
                            )
                        ],
                    ),
                ]
            ),
        ):
            return (
                typing_form(kinds.resolve(form)) == "Annotated"
                and qualified(kinds.resolve(field)) in FIELDS
                and generic(scalar, kinds=kinds)
            )
        case _:
            return False


def recursive(node: expr, *, alias: TypeAlias, parameter: str) -> bool:
    match node:
        case Subscript(value=Name(id=owner), slice=Name(id=argument)):
            return owner == alias.name.id and argument == parameter
        case _:
            return False


def frozen(owner: SymbolFact, *, kinds: SymbolKinds) -> bool:
    match kinds.definition(owner):
        case Defined(
            node=TypeAlias(type_params=[TypeVar(name=parameter)]) as alias
        ):
            pass
        case _:
            return False
    match FrozenList(alternatives(alias.value)):
        case (
            Name(id=scalar),
            Subscript(value=items, slice=item),
            Subscript(value=table, slice=Tuple(elts=[key, value])),
        ):
            return (
                scalar == parameter
                and qualified(kinds.resolve(items, module=owner.module))
                == "std.collections.FrozenList"
                and qualified(kinds.resolve(table, module=owner.module))
                == "std.collections.FrozenOrderedDict"
                and qualified(kinds.resolve(key, module=owner.module))
                == "builtins.str"
                and recursive(item, alias=alias, parameter=parameter)
                and recursive(value, alias=alias, parameter=parameter)
            )
        case _:
            return False


def ordered(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case _ if explicit_order(node, kinds=kinds):
            return True
        case Subscript(value=base, slice=scalar) if owner := kinds.resolve(
            base
        ):
            return explicit_order(scalar, kinds=kinds) and frozen(
                owner, kinds=kinds
            )
        case _:
            return False


def members(
    definition: Defined | None,
    *,
    kinds: SymbolKinds,
) -> Iterator[expr]:
    match definition:
        case Defined(
            value=Call(
                func=factory, args=[Constant(value=str()), Dict() as fields]
            ) as call
        ) if typing_form(kinds.resolve(factory)) == "TypedDict":
            yield from fields.values
            yield from (
                item.value
                for item in call.keywords
                if item.arg == "extra_items"
            )
        case Defined(node=ClassDef(bases=[base], body=items)) if (
            typing_form(kinds.resolve(base)) == "TypedDict"
        ):
            yield from (
                item.annotation for item in items if isinstance(item, AnnAssign)
            )
        case _:
            pass


def payload(node: expr, *, values: LocalValues) -> Iterator[SymbolFact]:
    match node:
        case Subscript(value=mapping, slice=Tuple(elts=[key, entry])) if (
            values.target(mapping) in MAPPINGS
            and values.target(key) == "builtins.str"
        ):
            yield from payload(entry, values=values)
        case Name() if (
            owner := values.kinds.resolve(node)
        ) and owner.file == values.file:
            yield owner
            definition = values.kinds.definition(owner)
            yield from (
                fact
                for field in members(definition, kinds=values.kinds)
                if isinstance(field, Name)
                and (fact := values.kinds.resolve(field))
            )
        case _:
            pass


def schemas(tree: Module, *, values: LocalValues) -> Iterator[SymbolFact]:
    for node in walk(tree):
        match node:
            case Call(func=codec, args=[target], keywords=[]) if (
                values.target(codec) == "std.codec.Toml"
            ):
                yield from payload(target, values=values)
            case _:
                pass


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    aliases = FrozenList(
        item
        for item in tree.body
        if isinstance(item, TypeAlias)
        and ordered(item.value, kinds=values.kinds)
    )
    if not aliases:
        return
    used = FrozenOrderedSet(schemas(tree, values=values))
    for alias in aliases:
        if values.kinds.declared(alias) in used:
            yield guided_finding(
                alias,
                rule=TOML_SCALAR_ORDER,
                message="This generic TOML scalar orders strings before dates and times by hand",
                guide=GUIDE,
            )
