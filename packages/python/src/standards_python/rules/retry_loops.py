from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Attribute,
    Await,
    Break,
    Call,
    Constant,
    Continue,
    ExceptHandler,
    Expr,
    For,
    FunctionDef,
    If,
    Name,
    Return,
    Try,
    While,
    expr,
    walk,
)
from typing import Final
lazy from ast import AST, Module, stmt
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import RETRY_WITH_SCHEDULE
from standards_python.rules.declared_types import value_type
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "use `retry(on=Pending)[schedule](body)` with the matching failure."
        " Keep the readiness check inside the body and one-time publication"
        " outside. For n attempts use `take(n - 1)` pauses after the first attempt"
    ),
    topic=Topic.CONTROL_FLOW,
)
GUIDANCE: Final = FrozenOrderedDict.of({RETRY_WITH_SCHEDULE: GUIDE})
ASYNC_SLEEP: Final = FrozenOrderedSet((
    "asyncio.tasks.sleep",
    "asyncio.sleep",
    "anyio._core._eventloop.sleep",
    "anyio.sleep",
    "trio.sleep",
))
BROAD: Final = FrozenOrderedSet((
    "builtins.BaseException",
    "builtins.Exception",
))
CONSUMERS: Final = FrozenOrderedSet((
    "get",
    "get_nowait",
    "receive",
    "recv",
    "readline",
    "readexactly",
    "next",
    "anext",
    "__next__",
    "__anext__",
    "pop",
    "popleft",
))


def mentions(node: AST, *, name: str) -> bool:
    return any(
        isinstance(child, Name) and child.id == name for child in walk(node)
    )


def pause(node: stmt, *, kinds: SymbolKinds) -> bool:
    match node:
        case Expr(value=Await(value=Call(func=called))):
            return qualified(kinds.resolve(called)) in ASYNC_SLEEP
        case Expr(value=Call(func=called)):
            return qualified(kinds.resolve(called)) == "time.sleep"
        case _:
            return False


def operation(node: expr) -> bool:
    match node:
        case Await(value=Name()):
            return True
        case Await(value=inner):
            return operation(inner)
        case Call(func=Attribute(attr=name) | Name(id=name)):
            return name not in CONSUMERS
        case _:
            return False


def polling(node: For | While, *, kinds: SymbolKinds) -> bool:
    match node.body:
        case [If(test=test, body=[Return() | Break()], orelse=[]), delay]:
            return operation(test) and pause(delay, kinds=kinds)
        case [
            first,
            If(test=test, body=[Return() | Break()], orelse=[]),
            delay,
        ]:
            pass
        case [
            first,
            If(test=test, body=[delay, Continue()], orelse=[]),
            Return() | Break(),
        ]:
            pass
        case _:
            return False
    match first:
        case (
            Assign(targets=[Name(id=name)], value=value)
            | AnnAssign(target=Name(id=name), value=expr() as value)
        ):
            return (
                operation(value)
                and mentions(test, name=name)
                and pause(delay, kinds=kinds)
            )
        case _:
            return False


def transient(node: Try, *, kinds: SymbolKinds) -> bool:
    match node:
        case Try(
            handlers=[ExceptHandler(type=expr() as caught, body=[delay])],
            finalbody=[],
        ) if qualified(kinds.resolve(caught)) not in BROAD and pause(
            delay, kinds=kinds
        ):
            pass
        case _:
            return False
    match node.body, node.orelse:
        case [Return(value=expr() as work)], []:
            return operation(work)
        case [Expr(value=work), Break()], []:
            return operation(work)
        case [Assign(value=work) | Expr(value=work)], [Return() | Break()]:
            return operation(work)
        case _:
            return False


def retrying(node: For | While, *, kinds: SymbolKinds) -> bool:
    match node:
        case While(test=Constant(value=True)):
            pass
        case For(
            target=Name(id=counter), iter=Call(func=sequence), body=[first, *_]
        ) if qualified(kinds.resolve(sequence)) == "builtins.range":
            match first:
                case Try(body=attempt):
                    if any(mentions(item, name=counter) for item in attempt):
                        return False
                case _:
                    if mentions(first, name=counter):
                        return False
        case _:
            return False
    match node.body:
        case [Try() as attempt]:
            return transient(attempt, kinds=kinds)
        case _:
            return polling(node, kinds=kinds)


def effect_call(
    call: Call,
    *,
    kinds: SymbolKinds,
    module: str | None = None,
) -> bool:
    if (fact := kinds.resolve(call.func, module=module)) is None:
        return False
    match kinds.definition(fact):
        case _ if qualified(fact) == "std.effect.settled":
            return True
        case Defined(
            node=FunctionDef(decorator_list=[outer, *_])
            | AsyncFunctionDef(decorator_list=[outer, *_])
        ):
            decorator = outer.func if isinstance(outer, Call) else outer
            return (
                qualified(kinds.resolve(decorator, module=fact.module))
                == "std.effect.effect"
            )
        case _:
            return False


def effect(node: expr, *, kinds: SymbolKinds) -> bool:
    ref = value_type(node, kinds=kinds)
    match node:
        case _ if (
            ref is not None
            and qualified(ref.symbol(kinds=kinds)) == "std.effect.Effect"
        ):
            return True
        case Call():
            return effect_call(node, kinds=kinds)
        case _:
            pass
    if (fact := kinds.resolve(node)) is None:
        return False
    match kinds.definition(fact):
        case Defined(value=Call() as called):
            return effect_call(called, kinds=kinds, module=fact.module)
        case _:
            return False


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case For() | While() if retrying(node, kinds=kinds):
                message = "this loop sleeps before retrying the same operation"
            case Call(func=Attribute(value=owner, attr="repeated")) if effect(
                owner, kinds=kinds
            ):
                message = "choose what happens to the last value on exhaustion when replacing `Effect.repeated`"
            case _:
                continue
        yield guided_finding(
            node, rule=RETRY_WITH_SCHEDULE, message=message, guide=GUIDE
        )
