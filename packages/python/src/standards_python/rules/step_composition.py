from ast import (
    Assign,
    Attribute,
    BinOp,
    Call,
    FunctionDef,
    Name,
    Return,
    RShift,
    YieldFrom,
    walk,
)
from itertools import pairwise
from typing import Final
lazy from ast import Module, expr, stmt
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict
from std.consumers import duplicated
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import COMPOSE_FORWARDED_STEPS
from standards_python.rules.declared_types import value_type
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import (
    Finding,
    dotted,
    guided_finding,
    parameters,
)

STEP: Final = "std.stream.step"
GUIDE: Final = Guided(
    note="compose the existing steps with `>>`. Keep `@do` when a later step also needs an earlier value",
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({COMPOSE_FORWARDED_STEPS: GUIDE})


def pipeline(node: expr, *, kinds: SymbolKinds, function: FunctionDef) -> bool:
    if (fact := kinds.resolve(node)) is None:
        return False
    owner = kinds.declared(function)
    if (
        owner is not None
        and fact.file == owner.file
        and fact.line >= function.lineno
    ):
        return False
    match kinds.definition(fact):
        case Defined(node=FunctionDef(decorator_list=[outer, *_])):
            return qualified(kinds.resolve(outer, module=fact.module)) == STEP
        case Defined(value=Call(func=build)) if (
            qualified(kinds.resolve(build, module=fact.module)) == STEP
        ):
            return True
        case _:
            ref = value_type(node, kinds=kinds)
            return (
                ref is not None
                and qualified(ref.symbol(kinds=kinds)) == "std.stream.Pipeline"
            )


def forwarded(
    statement: stmt,
    *,
    source: str,
    kinds: SymbolKinds,
    function: FunctionDef,
) -> str | None:
    match statement:
        case Assign(targets=[Name()], value=value) | Return(value=value):
            pass
        case _:
            return None
    match value:
        case YieldFrom(
            value=BinOp(
                left=Name(id=name),
                op=RShift(),
                right=(Name() | Attribute()) as step,
            )
        ) if name == source and pipeline(step, kinds=kinds, function=function):
            return dotted(step)
        case _:
            return None


def composition(function: FunctionDef, *, kinds: SymbolKinds) -> str | None:
    match parameters(function.args):
        case [argument] if not (
            function.args.kwonlyargs
            or function.args.vararg
            or function.args.kwarg
            or function.args.defaults
        ):
            previous = argument.arg
        case _:
            return None
    match function.body:
        case [Assign() as first, *_, Return()]:
            pass
        case _:
            return None
    names = FrozenList.of(
        target.id
        for statement in function.body
        if isinstance(statement, Assign)
        for target in statement.targets
        if isinstance(target, Name)
    )
    if previous in names or (names ^ duplicated(at_most=1)):
        return None
    steps = FrozenList(
        forwarded(first, source=previous, kinds=kinds, function=function),
        *(
            forwarded(
                statement, source=target.id, kinds=kinds, function=function
            )
            for prior, statement in pairwise(function.body)
            if isinstance(prior, Assign)
            for target in prior.targets
            if isinstance(target, Name)
        ),
    )
    if len(steps) != len(function.body) or None in steps:
        return None
    return " >> ".join(filter(None, steps))


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case FunctionDef(decorator_list=[outer, inner]) if (
                qualified(kinds.resolve(outer)) == STEP
                and qualified(kinds.resolve(inner)) == "std.effect.do"
            ):
                if expression := composition(node, kinds=kinds):
                    yield guided_finding(
                        node,
                        rule=COMPOSE_FORWARDED_STEPS,
                        message=f"`{node.name}` only forwards each step's result to the next",
                        guide=Guided(
                            note=f"compose the steps with `{node.name} = {expression}`",
                            topic=GUIDE.topic,
                        ),
                    )
            case _:
                pass
