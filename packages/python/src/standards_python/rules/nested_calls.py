from ast import (
    Attribute,
    Await,
    Call,
    ClassDef,
    FunctionDef,
    NamedExpr,
    Starred,
    Subscript,
    YieldFrom,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Callable, Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSequence, OrderedSet

from standards_python.rules.catalog import NESTED_CALLS
from standards_python.rules.record_fields import (
    DATACLASS_DECORATORS,
    NO_DECORATORS,
    RECORD_DECORATORS,
    RecordDefinitions,
    typing_form,
    unsubscripted,
)
from standards_python.rules.runtime_inputs import handles_parent
from standards_python.rules.source import (
    Finding,
    dotted,
    guided_finding,
    name_of,
)

LIMIT: Final = 3
RECORD_CHANGE: Final = ("std.record", "to")
DISPLAYS: Final = FrozenOrderedSet(
    ("std.collections", "FrozenList"),
    ("std.collections", "FrozenOrderedSet"),
    ("std.collections", "FrozenOrderedDict"),
    ("std.collections", "Relation"),
)
GUIDE: Final = Guided(
    note=(
        "compose a pipeline in execution order, such as `read_input(path) >> parse >> validate`"
        " for an effect. For a stream use `rows >> step ^ FrozenList`."
        " Run it once at the boundary. In synchronous code, pass a generator"
        " to its consumer or name the intermediate values."
        " Plain record construction can stay together, and so can the fields"
        " of a record change, `amend(old, to(Record, field=value))`"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({NESTED_CALLS: GUIDE})


def argument(node: expr) -> Call | None:
    match node:
        case Call():
            return node
        case (
            Attribute(value=child)
            | Subscript(value=child)
            | Await(value=child)
            | YieldFrom(value=child)
            | NamedExpr(value=child)
            | Starred(value=child)
        ):
            return argument(child)
        case _:
            return None


def inputs(call: Call) -> Iterator[Call]:
    return (
        nested
        for value in (*call.args, *(item.value for item in call.keywords))
        if (nested := argument(value)) is not None
    )


def lists_items(call: Call, *, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(unsubscripted(call.func))
    return fact is not None and (fact.module, fact.name) in DISPLAYS


def construction(call: Call, *, definitions: RecordDefinitions) -> bool:
    kinds = definitions.kinds
    target = unsubscripted(call.func)
    if (fact := kinds.resolve(target)) is None:
        return False
    return (fact.module, fact.name) == RECORD_CHANGE or builds_a_record(
        fact, definitions=definitions
    )


def builds_a_record(
    fact: SymbolFact,
    *,
    definitions: RecordDefinitions,
) -> bool:
    kinds = definitions.kinds
    match kinds.definition(fact):
        case Defined(node=ClassDef() as record):
            if any(
                isinstance(member, FunctionDef)
                and member.name in {"__init__", "__new__", "__post_init__"}
                for member in record.body
            ):
                return False
            bases = (unsubscripted(base) for base in record.bases)
            return definitions.decorated(record, owner=fact) or any(
                typing_form(kinds.resolve(base, module=fact.module))
                in {"NamedTuple", "TypedDict"}
                for base in bases
            )
        case Defined(value=Call(func=maker)):
            return (
                typing_form(kinds.resolve(maker, module=fact.module))
                == "NewType"
            )
        case _:
            return False


def operation_name(call: Call) -> str:
    target = unsubscripted(call.func)
    return dotted(target) or name_of(target) or "call"


type Operation = Callable[[Call], bool]
type Inputs = Callable[[Call], Iterator[Call]]


def chains(
    call: Call,
    *,
    operation: Operation,
    inner: Inputs,
) -> Iterator[FrozenList[Call]]:
    paths = FrozenList.of(
        path
        for child in inner(call)
        for path in chains(child, operation=operation, inner=inner)
    )
    if not operation(call):
        yield from paths
        return
    if not paths:
        yield FrozenList(call)
        return
    yield from (FrozenList(*path, call) for path in paths)


def order(path: OrderedSequence[Call]) -> str:
    names = " → ".join(operation_name(step) for step in path)
    return f"`{names}`"


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str] = NO_DECORATORS,
) -> Iterator[Finding]:
    definitions = RecordDefinitions(
        kinds=kinds,
        decorators=RECORD_DECORATORS | DATACLASS_DECORATORS | decorators,
    )
    calls = FrozenList.of(node for node in walk(tree) if isinstance(node, Call))

    def inner(call: Call) -> Iterator[Call]:
        return iter(()) if lists_items(call, kinds=kinds) else inputs(call)

    nested = FrozenOrderedSet.of(
        child for call in calls for child in inner(call)
    )

    def operation(call: Call) -> bool:
        return not construction(call, definitions=definitions)

    for call in calls:
        if call in nested or not any(
            grandchild for child in inner(call) for grandchild in inner(child)
        ):
            continue
        paths = FrozenList.of(
            path
            for path in chains(call, operation=operation, inner=inner)
            if len(path) >= LIMIT
        )
        yield from reported(paths, kinds=kinds)


def reported(
    paths: OrderedSequence[OrderedSequence[Call]],
    *,
    kinds: SymbolKinds,
) -> Iterator[Finding]:
    if not paths:
        return
    first, *_ = paths
    outer = next(reversed(first))
    if specific(paths, kinds=kinds):
        return
    names = ", ".join(map(order, paths))
    yield guided_finding(
        outer,
        rule=NESTED_CALLS,
        message=f"nested operations run from the inside out ({names})",
        guide=GUIDE,
    )


def specific(
    paths: OrderedSequence[OrderedSequence[Call]],
    *,
    kinds: SymbolKinds,
) -> bool:
    match paths:
        case [[*_, inner, outer]]:
            return handles_parent(outer, inner=inner, kinds=kinds)
        case _:
            return False
