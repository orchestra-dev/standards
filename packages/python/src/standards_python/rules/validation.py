from ast import (
    Attribute,
    BinOp,
    Call,
    ClassDef,
    Compare,
    Constant,
    Dict,
    FunctionDef,
    Gt,
    If,
    ImportFrom,
    Name,
    Return,
    RShift,
    Starred,
    Subscript,
    With,
    arg,
    keyword,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import VALIDATE_PARSED_VALUE
from standards_python.rules.codec_inputs import round_trip
from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.record_fields import (
    RECORD_DECORATORS,
    RecordDefinitions,
    arguments_of,
    qualified,
    typing_form,
)
from standards_python.rules.source import Finding, guided_finding, parameters

VALIDATE: Final = Guided(
    note=(
        "when std provides it, return `validated(value, Schema)` from `std.codec`."
        " It checks one parsed value, including a whole mapping or sequence,"
        " and returns a Result immediately. Keep `decode(Schema)` in a larger pipeline."
        " Keep the JSON check when the wire format matters. Removing a round trip"
        " can change the accepted values and turn Invalid JSON into Invalid data"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({VALIDATE_PARSED_VALUE: VALIDATE})
SCALARS: Final = FrozenOrderedSet((
    "builtins.str",
    "builtins.bool",
    "builtins.int",
    "builtins.float",
    "builtins.bytes",
))
CONTAINERS: Final = FrozenOrderedSet((
    "builtins.list",
    "builtins.tuple",
    "builtins.dict",
    "std.collections.FrozenList",
    "std.collections.FrozenOrderedDict",
    "std.collections.FrozenOrderedSet",
))
RUN: Final = "std.runtime.run"


def typed_record(
    record: ClassDef,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> bool:
    if any(
        isinstance(item, FunctionDef) and item.name == "parse"
        for item in record.body
    ):
        return False
    definitions = RecordDefinitions(kinds=kinds, decorators=RECORD_DECORATORS)
    return definitions.decorated(record, owner=owner) or any(
        typing_form(kinds.resolve(base, module=owner.module)) == "TypedDict"
        for base in record.bases
    )


def schema(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Subscript(value=base) if (
            qualified(kinds.resolve(base)) in CONTAINERS
        ):
            return all(schema(item, kinds=kinds) for item in arguments_of(node))
        case Name() | Attribute() if owner := kinds.resolve(node):
            pass
        case _:
            return False
    return qualified(owner) in SCALARS or record_schema(owner, kinds=kinds)


def record_schema(owner: SymbolFact, *, kinds: SymbolKinds) -> bool:
    match kinds.definition(owner):
        case Defined(node=ClassDef() as record):
            return typed_record(record, owner=owner, kinds=kinds)
        case Defined(
            value=Call(func=factory, args=[Constant(value=str()), Dict()])
        ):
            return (
                typing_form(kinds.resolve(factory, module=owner.module))
                == "TypedDict"
            )
        case _:
            return False


def core_option(call: Call) -> bool:
    match call.keywords:
        case []:
            return True
        case [keyword(arg="core_limit", value=Constant(value=int() as limit))]:
            return limit > 0
        case _:
            return False


def submission(group: With) -> Call | None:
    match group.body:
        case [
            Return(
                value=Call(
                    func=Attribute(value=Call() as call, attr="result"),
                    args=[],
                    keywords=[],
                )
            )
        ]:
            return call
        case _:
            return None


def submitted(
    branch: If,
    *,
    parameter: str,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> bool:
    match branch:
        case If(body=[With(items=[group]) as managed], orelse=[]):
            pass
        case _:
            return False
    match submission(managed):
        case (
            Call(
                func=Attribute(value=Name(id=thread), attr="submit"),
                args=[runner, Name(id=name)],
            ) as call
        ) if name == parameter and core_option(call):
            pass
        case _:
            return False
    match group.context_expr, group.optional_vars:
        case Call(func=pool), Name(id=worker):
            return (
                worker == thread
                and qualified(kinds.resolve(pool, module=owner.module))
                == "concurrent.futures.thread.ThreadPoolExecutor"
                and qualified(kinds.resolve(runner, module=owner.module)) == RUN
            )
        case _:
            return False


def forwarder(
    function: FunctionDef,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> bool:
    match function.body, parameters(function.args):
        case [
            *before,
            Return(value=Call(func=runner, args=[Name(id=name)]) as invoked),
        ], (argument,) if (
            name == argument.arg
            and core_option(invoked)
            and qualified(kinds.resolve(runner, module=owner.module)) == RUN
        ):
            pass
        case _:
            return False
    match before:
        case []:
            return True
        case [If() as branch] | [
            ImportFrom(module="concurrent.futures", level=0),
            If() as branch,
        ]:
            return submitted(branch, parameter=name, owner=owner, kinds=kinds)
        case _:
            return False


def runtime(node: expr, *, kinds: SymbolKinds) -> bool:
    owner = kinds.resolve(node)
    if owner is None:
        return False
    return qualified(owner) == RUN or forwards_run(owner, kinds=kinds)


def forwards_run(owner: SymbolFact, *, kinds: SymbolKinds) -> bool:
    match kinds.definition(owner):
        case Defined(node=FunctionDef(decorator_list=[]) as function):
            return forwarder(function, owner=owner, kinds=kinds)
        case _:
            return False


def parsed(node: expr, *, kinds: SymbolKinds) -> tuple[expr, expr] | None:
    match node:
        case BinOp(
            left=Call(func=ok, args=[item], keywords=[]),
            op=RShift(),
            right=Call(func=decode, args=[target], keywords=[]),
        ) if (
            not isinstance(item, Starred)
            and qualified(kinds.resolve(ok)) == "std.result.Ok"
            and qualified(kinds.resolve(decode)) == "std.codec.decode"
            and schema(target, kinds=kinds)
        ):
            return item, target
        case _:
            return None


def standalone(
    node: expr,
    *,
    kinds: SymbolKinds,
    handled: OrderedSet[expr],
) -> bool:
    match node:
        case Call(func=entry, args=[BinOp() as work]) if core_option(node):
            return (
                work not in handled
                and parsed(work, kinds=kinds) is not None
                and runtime(entry, kinds=kinds)
            )
        case Compare(left=BinOp() as work, ops=[Gt()], comparators=[entry]):
            return (
                work not in handled
                and parsed(work, kinds=kinds) is not None
                and qualified(kinds.resolve(entry)) == RUN
            )
        case _:
            return False


def schema_parameter(node: expr, *, kinds: SymbolKinds) -> bool:
    if (owner := kinds.resolve(node)) is None:
        return False
    match kinds.definition(owner):
        case Defined(node=arg(annotation=Subscript(value=base))):
            return qualified(kinds.resolve_annotation(base, owner=owner)) in {
                "builtins.type",
                "typing.TypeForm",
                "typing_extensions.TypeForm",
            }
        case _:
            return False


def through_json(function: FunctionDef, *, kinds: SymbolKinds) -> bool:
    match round_trip(function):
        case (
            Call(
                func=Attribute(value=output, attr="render"),
                args=[Name()],
                keywords=[],
            ),
            Call(func=reader, args=[target], keywords=[]),
        ):
            return (
                qualified(kinds.resolve(output)) == "std.codec.Json"
                and qualified(kinds.resolve(reader)) == "std.codec.Json"
                and (
                    schema(target, kinds=kinds)
                    or schema_parameter(target, kinds=kinds)
                )
            )
        case _:
            return False


def ordinary(tree: Module, *, kinds: SymbolKinds) -> Iterator[FunctionDef]:
    return (
        item
        for item in walk(tree)
        if isinstance(item, FunctionDef)
        and not any(
            qualified(kinds.resolve(decorator)) == "std.effect.do"
            for decorator in item.decorator_list
        )
    )


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    handled: OrderedSet[expr],
) -> Iterator[Finding]:
    for function in ordinary(tree, kinds=kinds):
        if through_json(function, kinds=kinds):
            yield guided_finding(
                function,
                rule=VALIDATE_PARSED_VALUE,
                message="This helper renders JSON only to parse it back into a schema",
                guide=VALIDATE,
            )
        sites = (
            node
            for node in lexical_nodes(function)
            if isinstance(node, (Call, Compare))
        )
        for node in sites:
            if standalone(node, kinds=kinds, handled=handled):
                yield guided_finding(
                    node,
                    rule=VALIDATE_PARSED_VALUE,
                    message="This runtime starts only to validate one parsed value",
                    guide=VALIDATE,
                )
