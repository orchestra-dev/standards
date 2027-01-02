import ast
from ast import (
    AnnAssign,
    Assign,
    AsyncFor,
    AsyncFunctionDef,
    Attribute,
    Await,
    Call,
    Compare,
    Constant,
    Expr,
    For,
    FunctionDef,
    IsNot,
    MatchAs,
    Name,
    NamedExpr,
    Not,
    Return,
    UnaryOp,
    While,
    match_case,
    walk,
)
from itertools import pairwise
from typing import Final
lazy from ast import expr, stmt
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePosixPath

from checks.base.imports import parsed_module
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Ok
lazy from checks.base.ast_grep import Match
lazy from std.collections import OrderedMapping

from standards_python.rules.vendor_literals import (
    resolved_nodes,
    scoped,
    source_position,
)

FOLD_RULES: Final = FrozenOrderedSet("name-each-value", "fold-the-accumulator")


def seed(statement: stmt) -> str | None:
    match statement:
        case (
            Assign(targets=[Name(id=name)], value=Call() | Await())
            | AnnAssign(target=Name(id=name), value=Call() | Await())
        ):
            return name
        case _:
            return None


def continuation(test: expr, *, held: str) -> NamedExpr | None:
    match test:
        case Compare(
            left=NamedExpr(
                target=Name(id=name), value=Await(value=Name(id=previous))
            ) as step,
            ops=[IsNot()],
            comparators=[Constant(value=None)],
        ) if name == previous == held:
            return step
        case UnaryOp(
            op=Not(),
            operand=Call(
                func=Name(id="isinstance"),
                args=[
                    NamedExpr(
                        target=Name(id=name),
                        value=Call(
                            func=Attribute(value=Name(id=previous)),
                            args=[],
                            keywords=[],
                        ),
                    ) as step,
                    Name(),
                ],
                keywords=[],
            ),
        ) if name == previous == held:
            return step
        case _:
            return None


def advances(loop: For | AsyncFor, *, held: str) -> Assign | None:
    match loop.target:
        case Name(id=item) if item != held:
            pass
        case _:
            return None
    if any(isinstance(node, NamedExpr) for node in walk(loop)):
        return None
    match loop.body:
        case [Assign() as step]:
            pass
        case [
            ast.Match(
                subject=Name(id=checked),
                cases=[
                    match_case(guard=None, body=[Return()]),
                    match_case(
                        pattern=MatchAs(pattern=None, name=None),
                        guard=None,
                        body=[Assign() as step],
                    ),
                ],
            )
        ] if checked == item:
            pass
        case _:
            return None
    match step:
        case Assign(
            targets=[Name(id=name)],
            value=Await(
                value=Call(
                    func=Name(id=callee), args=[Name(id=previous)], keywords=[]
                )
            ),
        ) if name == previous == held and callee == item:
            return step
        case Assign(
            targets=[Name(id=name)],
            value=Call(
                args=[
                    Name(id=previous),
                    Name(id=value) | Attribute(value=Name(id=value)),
                ],
                keywords=[],
            ),
        ) if (
            isinstance(loop, AsyncFor)
            and name == previous == held
            and value == item
        ):
            return step
        case _:
            return None


def carried(statement: stmt, *, held: str) -> Assign | NamedExpr | None:
    match statement:
        case While(
            test=test,
            body=[Expr(value=Constant(value=value))],
            orelse=[],
        ) if value is Ellipsis:
            return continuation(test, held=held)
        case For(orelse=[]) | AsyncFor(orelse=[]):
            return advances(statement, held=held)
        case _:
            return None


def steps(node: AsyncFunctionDef | FunctionDef) -> Iterator[Assign | NamedExpr]:
    return (
        step
        for initial, loop in pairwise(node.body)
        if (name := seed(initial)) and (step := carried(loop, held=name))
    )


def positions(text: str) -> Iterator[tuple[int, int]]:
    match parsed_module(text):
        case Ok(tree):
            pass
        case _:
            return iter(())
    lines = FrozenList.of(text.encode().splitlines())
    return (
        source_position(step.lineno, step.col_offset, lines=lines)
        for node, outer in resolved_nodes(tree, bindings=FrozenOrderedDict())
        if isinstance(node, AsyncFunctionDef | FunctionDef)
        and "isinstance" not in scoped(node, outer=outer)
        for step in steps(node)
    )


def reported(
    matched: Iterable[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[Match]:
    candidates = FrozenList.of(matched)
    paths = FrozenOrderedSet.of(
        match.path for match in candidates if match.rule in FOLD_RULES
    )
    allowed = FrozenOrderedSet.of(
        (path, line, column)
        for path, text in sources.items()
        if path in paths
        for line, column in positions(text)
    )
    return (
        match
        for match in candidates
        if match.rule not in FOLD_RULES
        or (match.path, match.line, match.column) not in allowed
    )
