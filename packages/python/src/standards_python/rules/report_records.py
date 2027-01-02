from ast import (
    AnnAssign,
    Attribute,
    Call,
    ClassDef,
    Constant,
    FunctionDef,
    Name,
    Return,
    Subscript,
    arg,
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

from standards_python.rules.catalog import (
    DECODE_REPORT_RECORD,
    RECORD_KEY_POLICY,
)
from standards_python.rules.record_fields import (
    RECORD_DECORATORS,
    RecordDefinitions,
    typing_form,
    unsubscripted,
)
from standards_python.rules.source import Finding, guided_finding

KEYS: Final = Guided(
    note=(
        'use `@keyed(camel)` from `std.schema` or `@keyed({"job_limit": "jobs"})`'
        " for aliases. Keep the unknown-field policy on `@record` and review any"
        " other settings before removing `@with_config`"
    ),
    topic=Topic.TYPES,
)
REPORT: Final = Guided(
    note=(
        "decode an extensible report with `Json(Case).parse(text)` or"
        " `path >> read >> decode(Json(Case))`. Give each partial record its own"
        ' `@record(unknown="ignore")` and use `@keyed(camel)` for wire names.'
        " Keep owned schemas strict and keep real conversions in named steps"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RECORD_KEY_POLICY: KEYS,
    DECODE_REPORT_RECORD: REPORT,
})


def conflicting(node: ClassDef, *, definitions: RecordDefinitions) -> bool:
    if len(node.decorator_list) <= 1 or not (
        owner := definitions.kinds.declared(node)
    ):
        return False
    names = FrozenOrderedSet.of(
        definitions.names_of_decorators(node, owner=owner)
    )
    return (
        "std.record.record" in names and "pydantic.config.with_config" in names
    )


def selected_key(node: expr, *, parameter: str) -> str | None:
    match node:
        case (
            Call(
                func=Attribute(value=Name(id=name), attr="get"),
                args=[Constant(value=str() as key)],
                keywords=[],
            )
            | Subscript(
                value=Name(id=name),
                slice=Constant(value=str() as key),
            )
        ) if name == parameter:
            return key
        case _:
            return None


def optional(
    field: AnnAssign,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> bool:
    annotation = unsubscripted(field.annotation)
    symbol = kinds.resolve(annotation, module=owner.module)
    return typing_form(symbol) == "NotRequired"


def report_fields(
    annotation: expr,
    *,
    kinds: SymbolKinds,
) -> OrderedSet[str]:
    if (owner := kinds.resolve(annotation)) is not None:
        match kinds.definition(owner):
            case Defined(
                node=ClassDef(bases=[base], keywords=options, body=body)
            ) if (
                any(option.arg == "extra_items" for option in options)
                and all(
                    option.arg != "total"
                    or (
                        isinstance(option.value, Constant)
                        and option.value.value is True
                    )
                    for option in options
                )
                and typing_form(kinds.resolve(base, module=owner.module))
                == "TypedDict"
            ):
                if any(
                    optional(line, owner=owner, kinds=kinds)
                    for line in body
                    if isinstance(line, AnnAssign)
                ):
                    return FrozenOrderedSet()
                return FrozenOrderedSet.of(
                    line.target.id
                    for line in body
                    if isinstance(line, AnnAssign)
                    and isinstance(line.target, Name)
                )
            case _:
                pass
    return FrozenOrderedSet()


def record_constructor(node: expr, *, definitions: RecordDefinitions) -> bool:
    if owner := definitions.kinds.resolve(node):
        match definitions.kinds.definition(owner):
            case Defined(node=ClassDef() as definition):
                return "std.record.record" in definitions.names_of_decorators(
                    definition, owner=owner
                )
            case _:
                pass
    return False


def projection(
    node: FunctionDef,
    *,
    definitions: RecordDefinitions,
) -> Call | None:
    parameters = node.args
    if parameters.vararg or parameters.kwarg:
        return None
    match (
        (*parameters.posonlyargs, *parameters.args, *parameters.kwonlyargs),
        node.body,
    ):
        case (
            [arg(arg=parameter, annotation=annotation)],
            [
                Return(
                    value=Call(func=target, args=[], keywords=options) as call
                )
            ],
        ) if annotation is not None and options:
            pass
        case _:
            return None
    selected = FrozenOrderedSet.of(
        selected_key(option.value, parameter=parameter)
        for option in options
        if option.arg is not None
    )
    if None in selected or len(selected) != len(options):
        return None
    fields = report_fields(annotation, kinds=definitions.kinds)
    if len(fields) != len(selected) or not all(
        key in selected for key in fields
    ):
        return None
    return call if record_constructor(target, definitions=definitions) else None


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    definitions = RecordDefinitions(kinds=kinds, decorators=RECORD_DECORATORS)
    for node in walk(tree):
        match node:
            case ClassDef() if conflicting(node, definitions=definitions):
                yield guided_finding(
                    node,
                    rule=RECORD_KEY_POLICY,
                    message="`@with_config` can replace a std record's unknown-field policy",
                    guide=KEYS,
                )
            case FunctionDef() if call := projection(
                node, definitions=definitions
            ):
                yield guided_finding(
                    call,
                    rule=DECODE_REPORT_RECORD,
                    message="an extensible report mapping only copies fields into a record",
                    guide=REPORT,
                )
            case _:
                pass
