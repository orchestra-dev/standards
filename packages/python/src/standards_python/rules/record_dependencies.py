from ast import (
    And,
    Assert,
    AsyncFunctionDef,
    Attribute,
    BoolOp,
    Call,
    ClassDef,
    Compare,
    Constant,
    Eq,
    FunctionDef,
    If,
    Is,
    IsNot,
    Match,
    MatchValue,
    Name,
    NotEq,
    Or,
    Raise,
    Return,
    Subscript,
    match_case,
    walk,
)
from typing import NamedTuple, final
lazy from ast import AST, Module, expr, stmt
lazy from collections.abc import Iterator

from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSequence

from standards_python.rules.declared_types import value_type
from standards_python.rules.record_fields import qualified


@final
class Guard(NamedTuple):
    choice: expr
    value: expr
    check: expr


@final
@stateful
class Dependency:
    choice: str
    value: expr
    payload: str
    line: int


def rejects(statement: stmt, *, kinds: SymbolKinds) -> bool:
    match statement:
        case Raise():
            return True
        case Return(value=Call(func=target)):
            return qualified(kinds.resolve(target)) == "std.result.Err"
        case _:
            return False


def required(
    statements: OrderedSequence[stmt],
    *,
    kinds: SymbolKinds,
) -> expr | None:
    match statements:
        case [Assert(test=test), *_]:
            return test
        case [If(test=test, body=[first, *_]), *_] if rejects(
            first, kinds=kinds
        ):
            return test
        case _:
            return None


def selected(test: expr, *, check: expr) -> Iterator[Guard]:
    match test:
        case Compare(
            left=left,
            ops=[Is() | IsNot() | Eq() | NotEq()],
            comparators=[right],
        ):
            yield Guard(choice=left, value=right, check=check)
            yield Guard(choice=right, value=left, check=check)
        case _:
            pass


def constraints(
    node: AST,
    *,
    kinds: SymbolKinds,
) -> Iterator[Guard]:
    match node:
        case If(test=BoolOp(op=And(), values=[a, b]), body=[first, *_]) if (
            rejects(first, kinds=kinds)
        ):
            pass
        case Assert(test=BoolOp(op=Or(), values=[a, b])):
            pass
        case If(test=test, body=body):
            if condition := required(FrozenList.of(body), kinds=kinds):
                yield from selected(test, check=condition)
            return
        case Match(subject=subject, cases=cases):
            for case in cases:
                match case:
                    case match_case(
                        pattern=MatchValue(value=value), guard=None, body=body
                    ) if condition := required(
                        FrozenList.of(body), kinds=kinds
                    ):
                        yield Guard(
                            choice=subject, value=value, check=condition
                        )
                    case match_case(
                        pattern=MatchValue(value=value),
                        guard=condition,
                        body=[first, *_],
                    ) if condition and rejects(first, kinds=kinds):
                        yield Guard(
                            choice=subject, value=value, check=condition
                        )
                    case _:
                        pass
            return
        case _:
            return
    yield from selected(a, check=b)
    yield from selected(b, check=a)


def field(node: expr) -> tuple[Name, str] | None:
    match node:
        case Attribute(value=Name() as owner, attr=key):
            return owner, key
        case Subscript(
            value=Name() as owner, slice=Constant(value=str() as key)
        ):
            return owner, key
        case _:
            return None


def dependency(guard: Guard) -> tuple[Name, Dependency] | None:
    match guard.check:
        case Compare(
            left=checked,
            ops=[Is() | IsNot()],
            comparators=[Constant(value=None)],
        ):
            pass
        case _:
            return None
    match field(guard.choice), field(checked):
        case (owner, choice), (other, payload) if (
            owner.id == other.id and choice != payload
        ):
            return owner, Dependency(
                choice=choice,
                value=guard.value,
                payload=payload,
                line=guard.choice.lineno,
            )
        case _:
            return None


def methods(node: ClassDef, *, kinds: SymbolKinds) -> Iterator[SymbolFact]:
    for entry in node.body:
        match entry:
            case FunctionDef() | AsyncFunctionDef() if not entry.decorator_list:
                inputs = (*entry.args.posonlyargs, *entry.args.args)
            case _:
                continue
        match inputs:
            case [receiver, *_] if fact := kinds.declared(receiver):
                yield fact
            case _:
                pass


def observed(
    tree: Module,
    *,
    kinds: SymbolKinds,
) -> Iterator[tuple[SymbolFact, Dependency]]:
    guards = FrozenList.of(
        found
        for node in walk(tree)
        if isinstance(node, If | Match | Assert)
        for guard in constraints(node, kinds=kinds)
        if (found := dependency(guard)) is not None
    )
    if not guards:
        return
    receivers = FrozenOrderedDict.of_pairs(
        (method, owner)
        for node in walk(tree)
        if isinstance(node, ClassDef) and (owner := kinds.declared(node))
        for method in methods(node, kinds=kinds)
    )
    for name, check in guards:
        fact = kinds.resolve(name)
        if fact and (record := receivers.get(fact)):
            yield record, check
        elif (ref := value_type(name, kinds=kinds)) and (
            target := ref.symbol(kinds=kinds)
        ):
            yield target, check
