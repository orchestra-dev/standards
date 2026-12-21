from ast import (
    Attribute,
    BinOp,
    ClassDef,
    FunctionDef,
    Name,
    RShift,
    Subscript,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined, SymbolFact
from librarian.core.symbols import SymbolKind
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules import declared_types, std_api, step_composition
from standards_python.rules.catalog import RECORD_AS_STREAM
from standards_python.rules.declared_types import TypeRef
from standards_python.rules.record_fields import (
    RECORD_DECORATORS,
    RecordDefinitions,
    arguments_of,
    qualified,
    typing_form,
)
from standards_python.rules.source import Finding, guided_finding, parameters
lazy from standards_python.rules.local_values import LocalValues

GUIDE: Final = Guided(
    note=(
        "a record enters the pipeline once, even when empty. For its rows use"
        " `streamed(report) >> rule_id` from std.stream, or select a collection field"
        " only if it represents exactly the same rows. Pass the record directly"
        " to a step that summarizes it"
    ),
    topic=Topic.COLLECTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({RECORD_AS_STREAM: GUIDE})
ROW_CONTAINERS: Final = FrozenOrderedSet((
    "typing.Collection",
    "typing.Sequence",
    "std.collections.OrderedCollection",
    "std.collections.OrderedSequence",
    "std.collections.OrderedSet",
))


def concrete(ref: TypeRef, *, kinds: SymbolKinds) -> SymbolFact | None:
    if resolved := declared_types.annotation(ref, kinds=kinds):
        match resolved.expression, resolved.symbol(kinds=kinds):
            case (
                (Name() | Attribute()),
                SymbolFact(kind=SymbolKind.CLASS) as fact,
            ):
                return fact
            case _:
                pass
    return None


def distinct_row(row: SymbolFact, *, kinds: SymbolKinds) -> bool:
    if qualified(row) == "builtins.object" or typing_form(row):
        return False
    match kinds.definition(row):
        case Defined(node=ClassDef(bases=bases)):
            return all(
                typing_form(
                    TypeRef(expression=base, owner=row).symbol(kinds=kinds)
                )
                != "Protocol"
                for base in bases
            )
        case _:
            return row.module == "builtins"


def row_of(owner: SymbolFact, *, kinds: SymbolKinds) -> SymbolFact | None:
    match kinds.definition(owner):
        case Defined(
            node=ClassDef(
                bases=[Subscript() as base], keywords=[], type_params=[]
            ) as record
        ):
            pass
        case _:
            return None
    definitions = RecordDefinitions(kinds=kinds, decorators=RECORD_DECORATORS)
    if not definitions.decorated(record, owner=owner):
        return None
    if any(
        isinstance(item, FunctionDef) and item.name == "__rshift__"
        for item in record.body
    ):
        return None
    parent = TypeRef(expression=base, owner=owner)
    if qualified(parent.symbol(kinds=kinds)) not in ROW_CONTAINERS:
        return None
    row = concrete(parent.child(base.slice), kinds=kinds)
    if row is None or not distinct_row(row, kinds=kinds):
        return None
    return row


def input_of(
    consumer: TypeRef,
    *,
    output: TypeRef,
    kinds: SymbolKinds,
) -> SymbolFact | None:
    result = concrete(output, kinds=kinds)
    if result is None or qualified(result) == "std.stream.Stream":
        return None
    return concrete(consumer, kinds=kinds)


def mapped_row(target: expr, *, kinds: SymbolKinds) -> SymbolFact | None:
    if declared := declared_types.value_type(target, kinds=kinds):
        match declared.expression:
            case Subscript() as pipeline if (
                qualified(declared.symbol(kinds=kinds)) == std_api.PIPELINE
            ):
                match arguments_of(pipeline):
                    case [item, result, *_]:
                        return input_of(
                            declared.child(item),
                            output=declared.child(result),
                            kinds=kinds,
                        )
                    case _:
                        pass
            case _:
                pass
    if (fact := kinds.resolve(target)) is None:
        return None
    match kinds.definition(fact):
        case Defined(
            node=FunctionDef(decorator_list=[stage], returns=output) as method
        ) if (
            output is not None
            and qualified(kinds.resolve(stage, module=fact.module))
            == step_composition.STEP
        ):
            match parameters(method.args):
                case [parameter] if parameter.annotation is not None:
                    return input_of(
                        TypeRef(expression=parameter.annotation, owner=fact),
                        output=TypeRef(expression=output, owner=fact),
                        kinds=kinds,
                    )
                case _:
                    pass
        case _:
            pass
    return None


def mismatch(node: BinOp, *, values: LocalValues) -> str | None:
    match node.left:
        case BinOp(left=record, op=RShift(), right=stage) if (
            values.target(stage) == std_api.PIPE
        ):
            source = record
        case BinOp():
            return None
        case _:
            source = node.left
    kinds = values.kinds
    ref = declared_types.value_type(
        source, kinds=kinds
    ) or declared_types.value_type(values.origin(source), kinds=kinds)
    if ref is None or (owner := ref.symbol(kinds=kinds)) is None:
        return None
    row = row_of(owner, kinds=kinds)
    if (
        row is None
        or row == owner
        or mapped_row(node.right, kinds=kinds) != row
    ):
        return None
    return f"the step consumes one `{row.name}`, but the input is the whole `{owner.name}` record"


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case BinOp(op=RShift()) if message := mismatch(node, values=values):
                yield guided_finding(
                    node, rule=RECORD_AS_STREAM, message=message, guide=GUIDE
                )
            case _:
                pass
