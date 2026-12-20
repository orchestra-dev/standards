from ast import (
    AST,
    Add,
    Assign,
    AsyncFor,
    AsyncFunctionDef,
    AsyncWith,
    BinOp,
    BoolOp,
    Call,
    Compare,
    Constant,
    ExceptHandler,
    For,
    FunctionDef,
    GtE,
    If,
    List,
    Lt,
    LtE,
    Module,
    Name,
    Not,
    Or,
    Raise,
    Return,
    Slice,
    Subscript,
    Try,
    TryStar,
    Tuple,
    UnaryOp,
    USub,
    While,
    With,
    compare,
    expr,
    match_case,
    stmt,
    walk,
)
from itertools import chain, pairwise
lazy from collections.abc import Iterable, Iterator

lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.declared_types import value_type
from standards_python.rules.record_fields import qualified


def bounds(test: expr, *, kinds: SymbolKinds) -> tuple[str, str] | None:
    match test:
        case UnaryOp(
            op=Not(),
            operand=Compare(
                left=Constant(value=0),
                ops=[LtE(), Lt()],
                comparators=[
                    Name(id=position),
                    Call(func=callee, args=[Name(id=sequence)], keywords=[]),
                ],
            ),
        ) if qualified(kinds.resolve(callee)) == "builtins.len":
            return sequence, position
        case BoolOp(
            op=Or(),
            values=[
                Compare(
                    left=Name(id=offset),
                    ops=[Lt()],
                    comparators=[Constant(value=0)],
                ),
                Compare(
                    left=Name(id=position),
                    ops=[GtE()],
                    comparators=[
                        Call(func=callee, args=[Name(id=sequence)], keywords=[])
                    ],
                ),
            ],
        ) if (
            offset == position
            and qualified(kinds.resolve(callee)) == "builtins.len"
        ):
            return sequence, position
        case _:
            return None


def immutable_sequence(node: Name, *, kinds: SymbolKinds) -> bool:
    ref = value_type(node, kinds=kinds)
    if ref is None:
        return False
    match qualified(ref.symbol(kinds=kinds)), ref.expression:
        case "std.collections.FrozenList", _:
            return True
        case "builtins.tuple", Subscript(
            slice=Tuple(elts=[_, Constant(value=tail)])
        ):
            return tail is Ellipsis
        case _:
            return False


def checked_subscript(
    guard: stmt,
    read: stmt,
    *,
    kinds: SymbolKinds,
    scope: SymbolFact,
) -> Subscript | None:
    match guard:
        case If(
            test=test,
            body=[Raise(exc=expr()) | Return(value=expr())],
            orelse=[],
        ):
            names = bounds(test, kinds=kinds)
        case _:
            return None
    match read:
        case (
            Return(value=Subscript() as access)
            | Assign(targets=[Name()], value=Subscript() as access)
        ):
            pass
        case _:
            return None
    match access:
        case Subscript(
            value=Name(id=sequence) as items, slice=Name(id=position) as index
        ) if names == (sequence, position) and stable_operands(
            items, index=index, kinds=kinds, scope=scope
        ):
            return access
        case _:
            return None


def is_local(node: Name, *, kinds: SymbolKinds, scope: SymbolFact) -> bool:
    fact = kinds.resolve(node)
    return (
        fact is not None
        and fact.module == scope.module
        and fact.name == f"{scope.name}.{node.id}"
    )


def stable_operands(
    items: Name,
    *,
    index: Name,
    kinds: SymbolKinds,
    scope: SymbolFact,
) -> bool:
    return (
        all(is_local(name, kinds=kinds, scope=scope) for name in (items, index))
        and (ref := value_type(index, kinds=kinds)) is not None
        and qualified(ref.symbol(kinds=kinds)) == "builtins.int"
        and immutable_sequence(items, kinds=kinds)
    )


def blocks(node: AST) -> Iterator[Iterable[stmt]]:
    match node:
        case Try() | TryStar():
            yield node.body
            yield node.orelse
            yield node.finalbody
        case If() | For() | AsyncFor() | While():
            yield node.body
            yield node.orelse
        case With() | AsyncWith() | ExceptHandler() | match_case():
            yield node.body
        case _:
            pass


def statements(
    function: FunctionDef | AsyncFunctionDef,
) -> Iterator[tuple[stmt, stmt]]:
    return chain(
        pairwise(function.body),
        chain.from_iterable(
            pairwise(block)
            for node in lexical_nodes(function)
            for block in blocks(node)
        ),
    )


def guarded_reads(node: AST, *, kinds: SymbolKinds) -> Iterator[Subscript]:
    match node:
        case FunctionDef() | AsyncFunctionDef() if scope := kinds.declared(
            node
        ):
            yield from filter(
                None,
                (
                    checked_subscript(guard, read, kinds=kinds, scope=scope)
                    for guard, read in statements(node)
                ),
            )
        case _:
            pass


def checked_reads(tree: Module, *, kinds: SymbolKinds) -> Iterator[Subscript]:
    return (
        access
        for node in walk(tree)
        for access in guarded_reads(node, kinds=kinds)
    )


def one_more(upper: expr, *, lower: expr) -> bool:
    match upper:
        case (
            BinOp(left=base, op=Add(), right=Constant(value=1))
            | BinOp(left=Constant(value=1), op=Add(), right=base)
        ):
            return compare(base, lower)
        case Constant(value=int() as stop) if isinstance(lower, Constant):
            return type(lower.value) is int and stop == lower.value + 1
        case _:
            return False


def singleton_slice(node: AST) -> Subscript | None:
    match node:
        case Assign(
            targets=[Tuple(elts=[Name()]) | List(elts=[Name()])],
            value=Subscript(
                slice=Slice(
                    lower=expr() as lower, upper=expr() as upper, step=None
                )
            ) as value,
        ) if not (
            isinstance(lower, UnaryOp) and isinstance(lower.op, USub)
        ) and one_more(upper, lower=lower):
            return value
        case _:
            return None


def singleton_unpacks(tree: Module) -> Iterator[Subscript]:
    return (
        read
        for node in walk(tree)
        if (read := singleton_slice(node)) is not None
    )
