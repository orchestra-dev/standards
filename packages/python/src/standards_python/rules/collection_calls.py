from ast import (
    AnnAssign,
    Assign,
    Call,
    DictComp,
    Expr,
    GeneratorExp,
    Lambda,
    ListComp,
    Name,
    SetComp,
    Starred,
    Subscript,
    iter_child_nodes,
    walk,
)
from typing import Final
lazy from ast import AST, Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import (
    EAGER_NEXT_DEFAULT,
    IGNORED_COMPREHENSION,
    NESTED_FROZEN_CONVERSION,
)
from standards_python.rules.source import Finding, guided_finding

LOOP: Final = Guided(
    note=(
        "pass the action into a loop, `for value in values: emit(value)`,"
        " and keep comprehensions for the values they build. Compose std effects with `each` and choose the concurrency limit explicitly"
    ),
    topic=Topic.CONTROL_FLOW,
)
DEFAULT: Final = Guided(
    note=(
        "match on `next(first, None)`, compute the fallback in `case None`,"
        " and return the hit in `case hit`. Use a distinct sentinel when"
        " the iterator can yield `None`."
        " Bind an intentionally eager default before calling `next`"
    ),
    topic=Topic.CONTROL_FLOW,
)
CONVERSION: Final = Guided(
    note=(
        "keep first-seen unique values in an `OrderedSet` and use an"
        " `OrderedSequence` when positions matter. Accept `Iterable` for"
        " one traversal or `OrderedCollection` for repeatable traversal."
        " Use `duplicates` from std.collections to test for duplicates"
    ),
    topic=Topic.COLLECTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    EAGER_NEXT_DEFAULT: DEFAULT,
    IGNORED_COMPREHENSION: LOOP,
    NESTED_FROZEN_CONVERSION: CONVERSION,
})
SEQUENCES_AND_SETS: Final = FrozenOrderedSet((
    ("std.collections", "FrozenList"),
    ("std.collections", "FrozenOrderedSet"),
))
FROZEN: Final = SEQUENCES_AND_SETS | FrozenOrderedSet((
    ("std.collections", "FrozenOrderedDict"),
))
CONSUMERS: Final = FROZEN | FrozenOrderedSet((
    ("builtins", "all"),
    ("builtins", "any"),
    ("builtins", "dict"),
    ("builtins", "frozenset"),
    ("builtins", "list"),
    ("builtins", "max"),
    ("builtins", "min"),
    ("builtins", "set"),
    ("builtins", "sorted"),
    ("builtins", "sum"),
    ("builtins", "tuple"),
))
NEXT: Final = ("builtins", "next")
SUM: Final = ("builtins", "sum")


def called(call: Call, *, kinds: SymbolKinds) -> tuple[str, str] | None:
    factory = call.func.value if isinstance(call.func, Subscript) else call.func
    fact = kinds.resolve(factory)
    return (fact.module, fact.name) if fact is not None else None


def discarded(node: AST, *, kinds: SymbolKinds) -> expr | None:
    match node:
        case Expr(
            value=(
                DictComp() | GeneratorExp() | ListComp() | SetComp()
            ) as value
        ):
            return value
        case (
            Expr(value=value)
            | Assign(value=value, targets=[Name(id="_")])
            | AnnAssign(value=value, target=Name(id="_"))
        ):
            match value:
                case Call(args=[GeneratorExp(elt=Call())], keywords=[]) if (
                    called(value, kinds=kinds) in FROZEN
                ):
                    return value
                case _:
                    return None
        case _:
            return None


def immediate_calls(node: AST) -> Iterator[Call]:
    match node:
        case Call():
            yield node
        case Lambda(args=arguments):
            yield from immediate_calls(arguments)
            return
        case GeneratorExp(generators=[first, *_]):
            yield from immediate_calls(first.iter)
            return
        case _:
            pass
    for child in iter_child_nodes(node):
        yield from immediate_calls(child)


def consumes(call: Call, *, kinds: SymbolKinds) -> bool:
    target = called(call, kinds=kinds)
    match call.args:
        case [GeneratorExp(), *remaining]:
            return target == NEXT or (
                target in CONSUMERS and (not remaining or target == SUM)
            )
        case _:
            return target == NEXT


def next_default(node: AST, *, kinds: SymbolKinds) -> Finding | None:
    match node:
        case Call(args=[first, default], keywords=[]) if (
            not isinstance(first, Starred)
            and not isinstance(default, Starred)
            and any(
                consumes(call, kinds=kinds) for call in immediate_calls(default)
            )
            and called(node, kinds=kinds) == NEXT
        ):
            return guided_finding(
                default,
                rule=EAGER_NEXT_DEFAULT,
                message="This fallback searches or consumes input before the first search",
                guide=DEFAULT,
            )
        case _:
            return None


def conversion(node: AST, *, kinds: SymbolKinds) -> Finding | None:
    match node:
        case Call(args=[Call() as inner], keywords=[]) if (
            called(node, kinds=kinds) in SEQUENCES_AND_SETS
            and (target := called(inner, kinds=kinds)) is not None
            and target in SEQUENCES_AND_SETS
        ):
            _, name = target
            return guided_finding(
                node,
                rule=NESTED_FROZEN_CONVERSION,
                message=f"This call immediately converts a complete `{name}`",
                guide=CONVERSION,
            )
        case _:
            return None


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for node in walk(tree):
        if value := discarded(node, kinds=kinds):
            yield guided_finding(
                value,
                rule=IGNORED_COMPREHENSION,
                message="Comprehension result discarded",
                guide=LOOP,
            )
        if fallback := next_default(node, kinds=kinds):
            yield fallback
        if nested := conversion(node, kinds=kinds):
            yield nested
