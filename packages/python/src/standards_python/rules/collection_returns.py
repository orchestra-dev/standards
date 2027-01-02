from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    AsyncWith,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    Dict,
    DictComp,
    Expr,
    For,
    FunctionDef,
    GeneratorExp,
    If,
    List,
    ListComp,
    Name,
    Return,
    SetComp,
    Subscript,
    Try,
    TryStar,
    Tuple,
    With,
    iter_child_nodes,
    walk,
)
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final, final
lazy from ast import AST, Module, expr, stmt
lazy from collections.abc import Iterable, Iterator

from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module
from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import stateful
from std.result import Ok
lazy from checks.base.ast_grep import Match
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import RETURN_THE_STREAM
from standards_python.rules.source import Finding, guided_finding
lazy from standards_python.rules.structure import Function
lazy from standards_python.rules.type_applications import IndexSymbols

GUIDE: Final = Guided(
    note=(
        "return an `Iterator` from a single-pass producer, including an exported"
        " one, and let the reader collect it where needed."
        " For a reusable or indexed sequence, keyed mapping or ordered set,"
        " declare `std.collections.OrderedSequence`, `std.collections.OrderedMapping`"
        " or `std.collections.OrderedSet` and return a frozen value"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({RETURN_THE_STREAM: GUIDE})
MATERIALIZERS: Final = FrozenOrderedSet(
    ("builtins", "dict"),
    ("builtins", "frozenset"),
    ("builtins", "list"),
    ("builtins", "set"),
    ("builtins", "tuple"),
)
FROZEN: Final = FrozenOrderedSet(
    ("std.collections", "FrozenList"),
    ("std.collections", "FrozenOrderedDict"),
    ("std.collections", "FrozenOrderedSet"),
)
LOOP_RULES: Final = FrozenOrderedSet(
    "yield-the-stream", "comprehension-past-a-guard"
)


@final
@stateful
class Accumulated:
    loop: For
    result: Return


STREAM_TYPES: Final = FrozenOrderedSet("Iterable", "Iterator", "Generator")


def frozen(node: expr, *, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(node.value if isinstance(node, Subscript) else node)
    return fact is not None and (fact.module, fact.name) in FROZEN


def materializer(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Attribute(value=owner, attr="of" | "of_pairs"):
            return frozen(owner, kinds=kinds)
        case _:
            fact = kinds.resolve(node)
            return (
                fact is not None and (fact.module, fact.name) in MATERIALIZERS
            )


def producer(annotation: expr | None, *, kinds: SymbolKinds) -> bool:
    match annotation:
        case None:
            return True
        case BinOp(left=left, op=BitOr(), right=right):
            return producer(left, kinds=kinds) or producer(right, kinds=kinds)
        case Subscript(value=base, slice=parameters):
            fact = kinds.resolve(base)
            if fact is not None and (fact.module, fact.name) == (
                "builtins",
                "tuple",
            ):
                match parameters:
                    case Tuple(elts=[_, Constant(value=tail)]):
                        return tail is Ellipsis
                    case _:
                        return False
            return producer(base, kinds=kinds)
        case _:
            fact = kinds.resolve(annotation)
            return fact is not None and (
                (fact.module, fact.name) in MATERIALIZERS | FROZEN
                or (fact.module == "typing" and fact.name in STREAM_TYPES)
            )


def borrowed(function: Function, *, kinds: SymbolKinds) -> bool:
    return (
        function.name.startswith("__") and function.name.endswith("__")
    ) or any(
        (fact := kinds.resolve(decorator)) is not None
        and fact.module in {"typing", "typing_extensions"}
        and fact.name in {"override", "overload"}
        for decorator in function.decorator_list
    )


def comprehended(node: expr | None, *, kinds: SymbolKinds) -> bool:
    match node:
        case ListComp() | DictComp() | SetComp():
            return True
        case Call(
            func=factory,
            args=[GeneratorExp() | ListComp() | DictComp() | SetComp()],
            keywords=[],
        ):
            return materializer(factory, kinds=kinds)
        case _:
            return False


def returned(node: AST, *, kinds: SymbolKinds) -> Iterator[Return]:
    match node:
        case Return(value=value) if comprehended(value, kinds=kinds):
            yield node
        case (
            FunctionDef()
            | AsyncFunctionDef()
            | ClassDef()
            | With()
            | AsyncWith()
            | Try()
            | TryStar()
        ):
            pass
        case _:
            for child in iter_child_nodes(node):
                yield from returned(child, kinds=kinds)


def filled_by(node: stmt) -> str | None:
    match node:
        case If(body=[body], orelse=[]):
            return filled_by(body)
        case Expr(
            value=Call(
                func=Attribute(
                    value=Name(id=name), attr="append" | "extend" | "add"
                )
            )
        ):
            return name
        case Assign(targets=[Subscript(value=Name(id=name))]):
            return name
        case _:
            return None


def empty_accumulator(node: stmt, *, kinds: SymbolKinds) -> str | None:
    match node:
        case (
            Assign(
                targets=[Name(id=name)],
                value=List(elts=[]) | Dict(keys=[]),
            )
            | AnnAssign(
                target=Name(id=name),
                value=List(elts=[]) | Dict(keys=[]),
            )
        ):
            return name
        case (
            Assign(targets=[Name(id=name)], value=Call() as create)
            | AnnAssign(target=Name(id=name), value=Call() as create)
        ) if (
            not create.args
            and not create.keywords
            and (
                materializer(create.func, kinds=kinds)
                or frozen(create.func, kinds=kinds)
            )
        ):
            return name
        case _:
            return None


def returned_name(value: expr | None, *, kinds: SymbolKinds) -> str | None:
    match value:
        case Name(id=name):
            return name
        case Call(func=factory, args=[Name(id=name)], keywords=[]) if (
            materializer(factory, kinds=kinds)
        ):
            return name
        case _:
            return None


def accumulated(
    body: Iterable[stmt],
    *,
    kinds: SymbolKinds,
) -> Iterator[Accumulated]:
    neighbors = pairwise(body)
    for (initial, _), (loop, result) in pairwise(neighbors):
        match loop, result:
            case For(body=[fill], orelse=[]), Return(value=value):
                name = empty_accumulator(initial, kinds=kinds)
                if (
                    name is not None
                    and name == filled_by(fill)
                    and name == returned_name(value, kinds=kinds)
                    and sum(
                        isinstance(use, Name) and use.id == name
                        for use in walk(loop)
                    )
                    == 1
                ):
                    yield Accumulated(loop=loop, result=result)
            case _:
                pass


def collected(function: Function, *, kinds: SymbolKinds) -> Iterator[Return]:
    for statement in function.body:
        yield from returned(statement, kinds=kinds)
    yield from (each.result for each in accumulated(function.body, kinds=kinds))


def producers(tree: Module, *, kinds: SymbolKinds) -> Iterator[Function]:
    for node in walk(tree):
        match node:
            case FunctionDef() | AsyncFunctionDef() if producer(
                node.returns, kinds=kinds
            ) and (not borrowed(node, kinds=kinds)):
                yield node
            case _:
                pass


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    return (
        guided_finding(
            result,
            rule=RETURN_THE_STREAM,
            message="This producer materializes the entire result for every caller",
            guide=GUIDE,
        )
        for function in producers(tree, kinds=kinds)
        for result in collected(function, kinds=kinds)
    )


def accumulated_loops(
    path: PurePosixPath,
    *,
    text: str,
    index: IndexSymbols,
) -> Iterator[tuple[int, int]]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            pass
        case _:
            return
    kinds = index(tree, path)
    for function in producers(tree, kinds=kinds):
        for each in accumulated(function.body, kinds=kinds):
            yield each.loop.lineno, each.loop.col_offset


def without_duplicate_loop_findings(
    matched: OrderedSequence[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
    index: IndexSymbols,
) -> Iterator[Match]:
    candidates = FrozenOrderedSet.of(
        item.path for item in matched if item.rule in LOOP_RULES
    )
    claimed = FrozenOrderedDict.of_pairs(
        (
            path,
            FrozenOrderedSet.of(
                accumulated_loops(path, text=text, index=index)
            ),
        )
        for path in candidates
        if (text := sources.get(path)) is not None
    )
    return (
        item
        for item in matched
        if item.rule not in LOOP_RULES
        or (item.line, item.column) not in claimed.get(item.path, ())
    )
