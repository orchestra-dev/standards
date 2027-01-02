from ast import (
    AnnAssign,
    Assert,
    Assign,
    Attribute,
    BinOp,
    BitXor,
    BoolOp,
    Call,
    Constant,
    DictComp,
    Expr,
    FunctionDef,
    GeneratorExp,
    If,
    IfExp,
    Lambda,
    ListComp,
    Name,
    Not,
    SetComp,
    Starred,
    Subscript,
    UnaryOp,
    While,
    iter_child_nodes,
    walk,
)
from typing import Final
lazy from ast import AST, Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import (
    EAGER_NEXT_DEFAULT,
    IGNORED_COMPREHENSION,
    LIMIT_DUPLICATES,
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
        " Use `items ^ duplicated()` with `duplicated` from std.consumers"
        " to test for duplicates"
    ),
    topic=Topic.COLLECTIONS,
)
LIMIT: Final = Guided(
    note=(
        "when your std pin supports the limit, use"
        " `if ids ^ duplicated(at_most=1):` for a truth test. To name the first"
        " hit, use `match ids ^ duplicated(at_most=1):`"
        " with `case [repeated]:` and `case _:`. A repeated `None` gives `[None]`."
        " No hit gives `[]`. In `ABBA`, the repeated value is `B` and the final"
        " `A` stays unread. Pass computed keys as a generator."
        " Keep the full scan when reading the tail matters"
    ),
    topic=Topic.COLLECTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    EAGER_NEXT_DEFAULT: DEFAULT,
    IGNORED_COMPREHENSION: LOOP,
    NESTED_FROZEN_CONVERSION: CONVERSION,
    LIMIT_DUPLICATES: LIMIT,
})
SEQUENCES_AND_SETS: Final = FrozenOrderedSet(
    ("std.collections", "FrozenList"), ("std.collections", "FrozenOrderedSet")
)
FROZEN: Final = SEQUENCES_AND_SETS | FrozenOrderedSet((
    "std.collections",
    "FrozenOrderedDict",
))
CONSUMERS: Final = FROZEN | FrozenOrderedSet(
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
)
NEXT: Final = ("builtins", "next")
SUM: Final = ("builtins", "sum")


def called(call: Call, *, kinds: SymbolKinds) -> tuple[str, str] | None:
    factory = call.func.value if isinstance(call.func, Subscript) else call.func
    fact = kinds.resolve(factory)
    return (fact.module, fact.name) if fact is not None else None


def read(call: Call, *, kinds: SymbolKinds) -> tuple[str, str] | None:
    match call.func:
        case Attribute(value=owner, attr="of" | "of_pairs"):
            factory = owner.value if isinstance(owner, Subscript) else owner
            fact = kinds.resolve(factory)
            target = (fact.module, fact.name) if fact is not None else None
            return target if target in FROZEN else None
        case _:
            return None


def converted(call: Call, *, kinds: SymbolKinds) -> tuple[str, str] | None:
    reader = read(call, kinds=kinds)
    if reader is not None:
        return reader
    target = called(call, kinds=kinds)
    return None if target in FROZEN else target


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
                    read(value, kinds=kinds) is not None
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
    target = converted(call, kinds=kinds)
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
            read(node, kinds=kinds) in SEQUENCES_AND_SETS
            and (
                target := read(inner, kinds=kinds) or called(inner, kinds=kinds)
            )
            is not None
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


def supports_limit(reduced: expr, *, kinds: SymbolKinds) -> bool:
    match reduced:
        case BinOp(op=BitXor(), right=Call(args=[], keywords=[]) as reduction):
            pass
        case _:
            return False
    target = kinds.resolve(reduction.func)
    if target is None or (target.module, target.name) != (
        "std.consumers",
        "duplicated",
    ):
        return False
    match kinds.definition(target):
        case Defined(node=FunctionDef() as declaration):
            return any(
                item.arg == "at_most" for item in declaration.args.kwonlyargs
            )
        case _:
            return False


def first_duplicate(node: Call, *, kinds: SymbolKinds) -> bool:
    match node:
        case Call(
            args=[
                Call(args=[BinOp() as repeated], keywords=[]) as source,
                *rest,
            ],
            keywords=[],
        ) if len(rest) <= 1:
            return (
                called(node, kinds=kinds) == NEXT
                and called(source, kinds=kinds) == ("builtins", "iter")
                and supports_limit(repeated, kinds=kinds)
            )
        case _:
            return False


def truth_operands(test: expr) -> Iterator[BinOp]:
    match test:
        case BinOp():
            yield test
        case BoolOp(values=values):
            for value in values:
                yield from truth_operands(value)
        case _:
            pass


def limited_uses(node: AST, *, kinds: SymbolKinds) -> Iterator[expr]:
    match node:
        case Call() if first_duplicate(node, kinds=kinds):
            yield node
        case Subscript(
            value=BinOp() as repeated, slice=Constant(value=int(0)) as key
        ) if key.value is not False:
            if supports_limit(repeated, kinds=kinds):
                yield node
        case (
            If(test=test)
            | While(test=test)
            | IfExp(test=test)
            | Assert(test=test)
            | UnaryOp(op=Not(), operand=test)
        ):
            yield from (
                reduced
                for reduced in truth_operands(test)
                if supports_limit(reduced, kinds=kinds)
            )
        case Call(args=[BinOp() as repeated], keywords=[]) if called(
            node, kinds=kinds
        ) == ("builtins", "bool") and supports_limit(repeated, kinds=kinds):
            yield node
        case _:
            pass


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for node in walk(tree):
        for site in limited_uses(node, kinds=kinds):
            yield guided_finding(
                site,
                rule=LIMIT_DUPLICATES,
                message="Only the first duplicate affects this result",
                guide=LIMIT,
            )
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
