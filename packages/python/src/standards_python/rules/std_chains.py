from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Attribute,
    BinOp,
    Call,
    FunctionDef,
    Module,
    Name,
    RShift,
    Subscript,
    walk,
)
from typing import Final, final
lazy from ast import AST, arg, expr
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import stateful
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.source import parameters

type Location = tuple[int, int]
type Use = Name | Attribute

RESULT_NAMES: Final = FrozenOrderedSet(("Ok", "Err", "Result"))
EFFECT_NAMES: Final = FrozenOrderedSet((
    "Effect",
    "awaited",
    "collected",
    "entered",
    "partitioned",
    "settled",
))
CHAIN_DECORATORS: Final = FrozenOrderedSet((
    ("std.effect", "do"),
    ("std.effect", "effect"),
    ("std.result", "catching"),
    ("std.result", "failing"),
    ("std.result", "failing_as"),
))


def location(node: Use | FunctionDef | AsyncFunctionDef) -> Location:
    return node.lineno, node.col_offset


def pipeline_input(node: FunctionDef | AsyncFunctionDef) -> arg | None:
    return next(iter((*node.args.posonlyargs, *node.args.args)), None)


def result_value(node: expr, *, kinds: SymbolKinds) -> bool:
    return (
        (fact := kinds.resolve(node)) is not None
        and fact.module == "std.result"
        and fact.name in {"Ok", "Err"}
    )


def chain_value(node: expr, *, kinds: SymbolKinds) -> bool:
    return (fact := kinds.resolve(node)) is not None and (
        (fact.module == "std.result" and fact.name in RESULT_NAMES)
        or (fact.module == "std.effect" and fact.name in EFFECT_NAMES)
        or (fact.module == "std.stream" and fact.name == "each")
    )


def receiver_types(node: AST) -> Iterator[tuple[Location, expr]]:
    match node:
        case FunctionDef() | AsyncFunctionDef():
            if node.returns is not None:
                yield location(node), node.returns
            yield from (
                ((argument.lineno, argument.col_offset), argument.annotation)
                for argument in parameters(node.args)
                if argument.annotation is not None
            )
        case AnnAssign(target=Name() as target):
            yield location(target), node.annotation
        case _:
            pass


def receiver_values(node: AST) -> Iterator[tuple[Location, expr]]:
    match node:
        case AnnAssign(target=Name() as target, value=value) if (
            value is not None
        ):
            yield location(target), value
        case Assign():
            yield from (
                (location(target), node.value)
                for target in node.targets
                if isinstance(target, Name)
            )
        case _:
            pass


def chain_annotation(annotation: expr, *, kinds: SymbolKinds) -> bool:
    bare = annotation.value if isinstance(annotation, Subscript) else annotation
    return chain_value(bare, kinds=kinds)


def chain_decorator(node: expr, *, kinds: SymbolKinds) -> bool:
    name = node.func if isinstance(node, Call) else node
    fact = kinds.resolve(name)
    return fact is not None and (fact.module, fact.name) in CHAIN_DECORATORS


def chain_declarations(
    tree: Module,
    *,
    kinds: SymbolKinds,
) -> Iterator[Location]:
    for node in walk(tree):
        yield from (
            place
            for place, annotation in receiver_types(node)
            if chain_annotation(annotation, kinds=kinds)
        )
        match node:
            case FunctionDef() | AsyncFunctionDef() if any(
                chain_decorator(item, kinds=kinds)
                for item in node.decorator_list
            ):
                yield location(node)
            case _:
                pass


@final
@stateful
class Receivers:
    file: PurePath
    kinds: SymbolKinds
    declared: FrozenOrderedSet[Location]
    values: FrozenOrderedDict[Location, expr]

    def location_of(self, node: expr) -> Location | None:
        fact = self.kinds.resolve(node)
        if fact is not None and fact.file == self.file:
            return fact.line, fact.column
        return None

    def holds(self, node: expr, *, seen: OrderedSet[Location]) -> bool:
        match node:
            case Call(func=callee):
                return chain_value(callee, kinds=self.kinds) or (
                    self.location_of(callee) in self.declared
                )
            case BinOp(left=left, op=RShift()):
                return self.holds(left, seen=seen)
            case Name() | Attribute():
                place = self.location_of(node)
                if place is None or place in seen:
                    return False
                value = self.values.get(place)
                return place in self.declared or (
                    value is not None
                    and self.holds(
                        value, seen=seen | FrozenOrderedSet((place,))
                    )
                )
            case _:
                return False


def chain_parts(node: AST) -> Iterator[tuple[expr, Use]]:
    match node:
        case BinOp(left=left, op=RShift(), right=Name() | Attribute() as step):
            yield left, step
        case _:
            pass


def chain_uses(
    tree: Module,
    *,
    kinds: SymbolKinds,
    file: PurePath,
) -> Iterator[Use]:
    links = FrozenList(
        link for node in walk(tree) for link in chain_parts(node)
    )
    if not links:
        return
    receivers = Receivers(
        file=file,
        kinds=kinds,
        declared=FrozenOrderedSet(chain_declarations(tree, kinds=kinds)),
        values=FrozenOrderedDict(
            entry for node in walk(tree) for entry in receiver_values(node)
        ),
    )
    yield from (
        step
        for left, step in links
        if receivers.holds(left, seen=FrozenOrderedSet())
    )


def step_location(
    node: Use,
    *,
    kinds: SymbolKinds,
    file: PurePath,
) -> Location | None:
    fact = kinds.resolve(node)
    if fact is not None and fact.file == file:
        return fact.line, fact.column
    return None


def bound_steps(
    tree: Module,
    *,
    kinds: SymbolKinds,
    file: PurePath,
) -> FrozenOrderedSet[Location]:
    uses = FrozenOrderedSet(chain_uses(tree, kinds=kinds, file=file))
    if not uses:
        return FrozenOrderedSet()
    bound = FrozenOrderedSet(
        place
        for node in uses
        if (place := step_location(node, kinds=kinds, file=file))
    )
    other_uses = (
        node
        for node in walk(tree)
        if isinstance(node, Name | Attribute) and node not in uses
    )
    ordinary = FrozenOrderedSet(
        place
        for node in other_uses
        if (place := step_location(node, kinds=kinds, file=file))
    )
    return bound - ordinary
