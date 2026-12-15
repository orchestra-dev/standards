import ast
from itertools import pairwise
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import RETURN_THE_STREAM
from standards_python.rules.source import Finding, guided_finding
lazy from standards_python.rules.structure import Function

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
MATERIALIZERS: Final = FrozenOrderedSet((
    ("builtins", "dict"),
    ("builtins", "frozenset"),
    ("builtins", "list"),
    ("builtins", "set"),
    ("builtins", "tuple"),
    ("std.collections", "FrozenList"),
    ("std.collections", "FrozenOrderedDict"),
    ("std.collections", "FrozenOrderedSet"),
))
VARIADIC_TUPLE_ARGUMENTS: Final = 2
STREAM_TYPES: Final = FrozenOrderedSet(("Iterable", "Iterator", "Generator"))


def materializer(node: ast.expr, *, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(node)
    return fact is not None and (fact.module, fact.name) in MATERIALIZERS


def producer(annotation: ast.expr | None, *, kinds: SymbolKinds) -> bool:
    match annotation:
        case None:
            return True
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return producer(left, kinds=kinds) or producer(right, kinds=kinds)
        case ast.Subscript(value=base, slice=parameters):
            fact = kinds.resolve(base)
            if fact is not None and (fact.module, fact.name) == (
                "builtins",
                "tuple",
            ):
                return isinstance(parameters, ast.Tuple) and (
                    len(parameters.elts) == VARIADIC_TUPLE_ARGUMENTS
                    and isinstance(final := parameters.elts[-1], ast.Constant)
                    and final.value is Ellipsis
                )
            return producer(base, kinds=kinds)
        case _:
            fact = kinds.resolve(annotation)
            return fact is not None and (
                (fact.module, fact.name) in MATERIALIZERS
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


def comprehended(node: ast.expr | None, *, kinds: SymbolKinds) -> bool:
    match node:
        case ast.ListComp() | ast.DictComp() | ast.SetComp():
            return True
        case ast.Call(
            func=factory,
            args=[
                ast.GeneratorExp()
                | ast.ListComp()
                | ast.DictComp()
                | ast.SetComp()
            ],
            keywords=[],
        ):
            return materializer(factory, kinds=kinds)
        case _:
            return False


def returned(node: ast.AST, *, kinds: SymbolKinds) -> Iterator[ast.Return]:
    match node:
        case ast.Return(value=value) if comprehended(value, kinds=kinds):
            yield node
        case (
            ast.FunctionDef()
            | ast.AsyncFunctionDef()
            | ast.ClassDef()
            | ast.With()
            | ast.AsyncWith()
            | ast.Try()
            | ast.TryStar()
        ):
            pass
        case _:
            for child in ast.iter_child_nodes(node):
                yield from returned(child, kinds=kinds)


def filled_by(node: ast.stmt) -> str | None:
    match node:
        case ast.If(body=[body], orelse=[]):
            return filled_by(body)
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id=name), attr="append" | "extend" | "add"
                )
            )
        ):
            return name
        case ast.Assign(targets=[ast.Subscript(value=ast.Name(id=name))]):
            return name
        case _:
            return None


def empty_accumulator(node: ast.stmt, *, kinds: SymbolKinds) -> str | None:
    match node:
        case (
            ast.Assign(
                targets=[ast.Name(id=name)],
                value=ast.List(elts=[]) | ast.Dict(keys=[]),
            )
            | ast.AnnAssign(
                target=ast.Name(id=name),
                value=ast.List(elts=[]) | ast.Dict(keys=[]),
            )
        ):
            return name
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as create)
            | ast.AnnAssign(
                target=ast.Name(id=name), value=ast.Call() as create
            )
        ) if (
            not create.args
            and not create.keywords
            and materializer(create.func, kinds=kinds)
        ):
            return name
        case _:
            return None


def returned_name(value: ast.expr | None, *, kinds: SymbolKinds) -> str | None:
    match value:
        case ast.Name(id=name):
            return name
        case ast.Call(func=factory, args=[ast.Name(id=name)], keywords=[]) if (
            materializer(factory, kinds=kinds)
        ):
            return name
        case _:
            return None


def accumulated(
    body: Iterable[ast.stmt], *, kinds: SymbolKinds
) -> Iterator[ast.Return]:
    neighbors = pairwise(body)
    for (initial, _), (loop, result) in pairwise(neighbors):
        match loop, result:
            case ast.For(body=[fill], orelse=[]), ast.Return(value=value):
                name = empty_accumulator(initial, kinds=kinds)
                if (
                    name is not None
                    and name == filled_by(fill)
                    and name == returned_name(value, kinds=kinds)
                    and sum(
                        isinstance(use, ast.Name) and use.id == name
                        for use in ast.walk(loop)
                    )
                    == 1
                ):
                    yield result
            case _:
                pass


def collected(
    function: Function, *, kinds: SymbolKinds
) -> Iterator[ast.Return]:
    for statement in function.body:
        yield from returned(statement, kinds=kinds)
    yield from accumulated(function.body, kinds=kinds)


def producers(tree: ast.Module, *, kinds: SymbolKinds) -> Iterator[Function]:
    return (
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and producer(node.returns, kinds=kinds)
        and not borrowed(node, kinds=kinds)
    )


def findings(tree: ast.Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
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
