from ast import (
    AsyncFunctionDef,
    Attribute,
    Call,
    FunctionDef,
    GeneratorExp,
    Name,
    Subscript,
    YieldFrom,
    comprehension,
    unparse,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import COLLECTION_PIPELINE
from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.declared_types import TypeRef, value_type
from standards_python.rules.record_fields import arguments_of, qualified
from standards_python.rules.source import Finding, dotted, guided_finding

GUIDE: Final = Guided(
    note=(
        "compose `std.stream.each(step, at_once=1)` after a step that returns a collection. Use `Ok(items)` to start from a whole collection."
        " Set a limit for concurrent work. Keep formerly unbounded work explicit"
        " with `at_once=None` when upgrading to a serial default."
        " Preserve spacing, sorting and failure order. Serial failure can leave"
        " the rest of an iterator unread. Keep `stream >> step ^ collect()` for streams"
    ),
    topic=Topic.COLLECTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({COLLECTION_PIPELINE: GUIDE})
EFFECT: Final = "std.effect.collected"
RESULT: Final = "std.result.collected"
COLLECTIONS: Final = FrozenOrderedSet((
    "builtins.list",
    "builtins.tuple",
    "builtins.range",
    "typing.Iterable",
    "typing.Iterator",
    "typing.Collection",
    "typing.Sequence",
    "std.collections.FrozenList",
    "std.collections.FrozenOrderedSet",
    "std.collections.OrderedSequence",
    "std.collections.OrderedCollection",
    "std.collections.OrderedSet",
))
RESULTS: Final = FrozenOrderedSet((
    "std.result.Result",
    "std.result.Steps",
    "std.result.Ok",
    "std.result.Err",
))
EFFECTS: Final = FrozenOrderedSet(("std.effect.Effect", "std.effect.Steps"))
DECORATORS: Final = FrozenOrderedDict.of({
    "std.effect.Steps": "std.effect.do",
    "std.result.Steps": "std.result.do",
})
CODECS: Final = FrozenOrderedSet((
    "std.codec.Json",
    "std.codec.Toml",
    "std.codec.Utf8",
))


def declared_output(
    node: FunctionDef | AsyncFunctionDef,
    *,
    ref: TypeRef,
    kinds: SymbolKinds,
    collector: str,
) -> bool:
    if ref.owner is None:
        return False
    name = qualified(ref.symbol(kinds=kinds))
    match node:
        case AsyncFunctionDef(decorator_list=[Call(func=wrapper)]):
            return (
                name in COLLECTIONS
                and qualified(kinds.resolve(wrapper, module=ref.owner.module))
                == "std.effect.catching"
            )
        case AsyncFunctionDef(decorator_list=[wrapper]):
            return (
                collector == EFFECT
                and name in RESULTS
                and qualified(kinds.resolve(wrapper, module=ref.owner.module))
                == "std.effect.effect"
            )
        case FunctionDef(decorator_list=[wrapper]):
            return qualified(
                kinds.resolve(wrapper, module=ref.owner.module)
            ) == DECORATORS.get(name)
        case FunctionDef(decorator_list=[]):
            return name not in DECORATORS
        case _:
            return False


def returned(
    function: expr,
    *,
    kinds: SymbolKinds,
    collector: str = EFFECT,
) -> TypeRef | None:
    if (fact := kinds.resolve(function)) is None:
        return None
    match kinds.definition(fact):
        case Defined(node=(FunctionDef() | AsyncFunctionDef()) as node) if (
            node.returns is not None
        ):
            ref = TypeRef(expression=node.returns, owner=fact)
            return (
                ref
                if declared_output(
                    node, ref=ref, kinds=kinds, collector=collector
                )
                else None
            )
        case _:
            return None


def produced(call: Call, *, kinds: SymbolKinds) -> bool:
    match call.func:
        case Attribute(value=Call() as inner, attr="failing_as"):
            return produced(inner, kinds=kinds)
        case _:
            pass
    if (ref := returned(call.func, kinds=kinds)) is None:
        return False
    match ref.expression, qualified(ref.symbol(kinds=kinds)):
        case Subscript() as generic, name if name in RESULTS | EFFECTS:
            match arguments_of(generic):
                case [first, *_]:
                    return (
                        qualified(ref.child(first).symbol(kinds=kinds))
                        in COLLECTIONS
                    )
                case _:
                    return False
        case _, name:
            return name in COLLECTIONS


def collection(source: expr, *, kinds: SymbolKinds) -> bool:
    if ref := value_type(source, kinds=kinds):
        return qualified(ref.symbol(kinds=kinds)) in COLLECTIONS
    if (fact := kinds.resolve(source)) is None:
        return False
    match kinds.definition(fact):
        case Defined(value=YieldFrom(value=Call() as call)):
            return qualified(kinds.resolve(call.func)) in {
                EFFECT,
                RESULT,
            } or produced(call, kinds=kinds)
        case _:
            return False


def mapped(node: expr, *, kinds: SymbolKinds) -> tuple[expr, expr] | None:
    match node:
        case Call(func=callee, args=[step, source], keywords=[]) if (
            qualified(kinds.resolve(callee)) == "builtins.map"
        ):
            return step, source
        case GeneratorExp(
            elt=Call(func=step, args=[Name(id=argument)], keywords=[]),
            generators=[
                comprehension(
                    target=Name(id=element), iter=source, ifs=[], is_async=0
                )
            ],
        ) if argument == element and dotted(step) != element:
            return step, source
        case _:
            return None


def operation(step: expr, *, kinds: SymbolKinds, collector: str) -> str | None:
    match step:
        case Attribute(value=codec, attr="parse") if (
            qualified(kinds.resolve(codec)) in CODECS
        ):
            return f"decode({unparse(codec)})"
        case _:
            pass
    if (ref := returned(step, kinds=kinds, collector=collector)) is None:
        return None
    kind = qualified(ref.symbol(kinds=kinds))
    if kind in RESULTS or (collector == EFFECT and kind in EFFECTS):
        return dotted(step)
    return None


def schedule(call: Call, *, collector: str) -> str | None:
    if collector == RESULT:
        return None if call.keywords else "at_once=1"
    if any(key.arg not in {"at_once", "spaced"} for key in call.keywords):
        return None
    supplied = (unparse(key) for key in call.keywords)
    if any(key.arg == "at_once" for key in call.keywords):
        return ", ".join(supplied)
    return ", ".join((*supplied, "at_once=None"))


def remedy(call: Call, *, kinds: SymbolKinds) -> str | None:
    collector = qualified(kinds.resolve(call.func))
    if collector not in {EFFECT, RESULT} or len(call.args) != 1:
        return None
    (argument,) = call.args
    if (pair := mapped(argument, kinds=kinds)) is None:
        return None
    step, source = pair
    if not collection(source, kinds=kinds):
        return None
    name = operation(step, kinds=kinds, collector=collector)
    options = schedule(call, collector=collector)
    match name, options:
        case str(), str():
            return f"Ok({unparse(source)}) >> each({name}, {options})"
        case _:
            return None


def functions(tree: Module, *, kinds: SymbolKinds) -> Iterator[FunctionDef]:
    for node in walk(tree):
        match node:
            case FunctionDef() if any(
                qualified(kinds.resolve(decorator)) == "std.effect.do"
                for decorator in node.decorator_list
            ):
                yield node
            case _:
                pass


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for function in functions(tree, kinds=kinds):
        for node in lexical_nodes(function):
            match node:
                case YieldFrom(value=Call() as call):
                    if plan := remedy(call, kinds=kinds):
                        yield guided_finding(
                            call,
                            rule=COLLECTION_PIPELINE,
                            message="this collection step only applies one operation to each input",
                            guide=Guided(
                                note=f"compose `{plan}`. {GUIDE.note}",
                                topic=GUIDE.topic,
                            ),
                        )
                case _:
                    pass
