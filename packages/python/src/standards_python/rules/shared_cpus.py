from ast import (
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BoolOp,
    Call,
    Constant,
    Div,
    For,
    FormattedValue,
    FunctionDef,
    JoinedStr,
    Name,
    Or,
    RShift,
    Starred,
    With,
    walk,
)
from itertools import pairwise
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from std.collections import OrderedSequence, OrderedSet

from standards_python.rules.catalog import SHARED_CPU_RESERVATION
from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.host_paths import OPEN
from standards_python.rules.local_values import LocalValues
from standards_python.rules.runtime_inputs import COMMANDS
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "use `std.runtime.reserved_cores` with a shared user cache. For a fresh"
        " four-job limit, bind `reserve = jobs.built_by(reserved_cores(at_most=4, wait=True))`"
        " on an int capability. Return `reserve(jobs >> mutants)` to release slots"
        " after this check, including on failure or cancellation. The tool gets"
        " the count actually granted. If you hold one slot, request only the extras"
        " with `reserved_cores(at_most=3) >> partial(add, 1)` without waiting."
        " A nonblocking reservation can return zero. Keep ownership explicit when a fork inherits locks"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({SHARED_CPU_RESERVATION: GUIDE})
COUNTS: Final = FrozenOrderedSet(
    "os.cpu_count", "os.process_cpu_count", "multiprocessing.cpu_count"
)
JOBS: Final = FrozenOrderedSet[str]("-j", "--jobs")
WORKERS: Final = FrozenOrderedSet[str]("-n", "--numprocesses")
CHILDREN: Final = FrozenOrderedSet[str]("--max-children")
OPENERS: Final = OPEN | FrozenOrderedSet("os.open")
LOCKS: Final = FrozenOrderedSet("fcntl.flock", "fcntl.lockf")
FORKS: Final = FrozenOrderedSet("os.fork", "os.forkpty")


def machine(node: expr, *, values: LocalValues) -> bool:
    match values.origin(node):
        case BoolOp(op=Or(), values=[count, Constant(value=1)]):
            return machine(count, values=values)
        case Call(func=callee, args=[], keywords=[]):
            return values.target(callee) in COUNTS
        case Call(func=callee, args=[count], keywords=[]):
            return values.target(callee) == "builtins.str" and machine(
                count, values=values
            )
        case JoinedStr(values=[FormattedValue(value=count)]):
            return machine(count, values=values)
        case _:
            return False


def flags(argv: OrderedSequence[expr]) -> OrderedSet[str]:
    match argv:
        case [Constant(value="uv"), Constant(value="run"), *args]:
            return flags(FrozenList.of(args))
        case [
            Constant(value="cargo"),
            Constant(value="mutants" | "build" | "check" | "test"),
            *_,
        ] | [Constant(value="cargo-mutants"), *_]:
            return JOBS
        case [Constant(value="mutmut"), Constant(value="run"), *_]:
            return CHILDREN
        case [Constant(value="pytest"), *_]:
            return WORKERS
        case _:
            return FrozenOrderedSet()


def inline(
    node: expr,
    *,
    options: OrderedSet[str],
    values: LocalValues,
) -> bool:
    match node:
        case JoinedStr(
            values=[Constant(value=str() as flag), FormattedValue(value=count)]
        ):
            return (
                flag.endswith("=")
                and flag.removesuffix("=") in options
                and machine(count, values=values)
            )
        case _:
            return False


def words(call: Call, *, values: LocalValues) -> OrderedSequence[expr]:
    match values.target(call.func), call.args:
        case "std.command.Argv", [Starred(value=argv)]:
            return values.sequence(argv)
        case "std.command.Argv", items:
            return FrozenList.of(items)
        case target, [argv, *_] if target in COMMANDS:
            return values.sequence(argv)
        case _:
            return FrozenList()


def budget(
    args: OrderedSequence[expr],
    *,
    values: LocalValues,
) -> expr | None:
    if not (options := flags(args)):
        return None
    for previous, current in pairwise(args):
        match previous:
            case Constant(value="--"):
                return None
            case Constant(value=str() as option) if (
                option in options and machine(current, values=values)
            ):
                return current
            case _:
                if inline(current, options=options, values=values):
                    return current
    return None


def numbered(node: expr, *, index: Name, values: LocalValues) -> bool:
    match values.origin(node):
        case BinOp(op=Div(), right=part):
            pass
        case _:
            return False
    match part:
        case Call(func=cast, args=[Name() as number]) if (
            values.target(cast) == "builtins.str"
        ):
            pass
        case (
            JoinedStr(values=[FormattedValue(value=Name() as number), *_])
            | JoinedStr(
                values=[
                    Constant(value=str()),
                    FormattedValue(value=Name() as number),
                    *_,
                ]
            )
        ):
            pass
        case _:
            return False
    return number.id == index.id and values.kinds.resolve(
        number
    ) == values.kinds.declared(index)


def opened(node: expr, *, index: Name, values: LocalValues) -> bool:
    match values.origin(node):
        case Call(func=callee, args=[path, *_]) if (
            values.target(callee) in OPENERS
        ):
            return numbered(path, index=index, values=values)
        case Call(func=Attribute(value=path, attr="open")):
            return numbered(path, index=index, values=values)
        case _:
            return False


def descriptor(
    node: expr,
    *,
    loop: For,
    index: Name,
    values: LocalValues,
) -> bool:
    return opened(node, index=index, values=values) or managed(
        node, loop=loop, index=index, values=values
    )


def managed(node: expr, *, loop: For, index: Name, values: LocalValues) -> bool:
    match node:
        case (Name() as handle) | Call(
            func=Attribute(value=Name() as handle, attr="fileno")
        ):
            pass
        case _:
            return False
    return any(
        isinstance(item.optional_vars, Name)
        and values.kinds.declared(item.optional_vars)
        == values.kinds.resolve(handle)
        and opened(item.context_expr, index=index, values=values)
        for scope in lexical_nodes(loop)
        if isinstance(scope, With)
        for item in scope.items
    )


def takes_lock(step: expr, *, values: LocalValues) -> bool:
    match step:
        case Call(func=wrapper, args=[attempt]) if (
            values.target(wrapper) == "std.files.waiting"
        ):
            return takes_lock(attempt, values=values)
        case Call(func=lock):
            return values.target(lock) == "std.files.exclusive"
        case _:
            return False


def taken(node: expr, *, loop: For, index: Name, values: LocalValues) -> bool:
    match node:
        case BinOp(left=path, op=RShift(), right=step):
            return takes_lock(step, values=values) and numbered(
                path, index=index, values=values
            )
        case Call(func=lock, args=[handle, mode]) if (
            values.target(lock) in LOCKS
        ):
            return any(
                isinstance(flag, (Name, Attribute))
                and values.target(flag) == "fcntl.LOCK_EX"
                for flag in walk(mode)
            ) and descriptor(handle, loop=loop, index=index, values=values)
        case _:
            return False


def private_pool(loop: For, *, values: LocalValues) -> bool:
    match loop:
        case For(target=Name() as index, iter=Call(func=span, args=[size])) if (
            values.target(span) == "builtins.range"
            and machine(size, values=values)
        ):
            pass
        case _:
            return False
    return any(
        taken(node, loop=loop, index=index, values=values)
        for node in lexical_nodes(loop)
        if isinstance(node, (BinOp, Call))
    )


def transferred(tree: Module, *, values: LocalValues) -> Iterator[For]:
    for owner in walk(tree):
        match owner:
            case FunctionDef() | AsyncFunctionDef() | Module():
                pass
            case _:
                continue
        if any(
            isinstance(node, Call) and values.target(node.func) in FORKS
            for node in lexical_nodes(owner)
        ):
            yield from (
                node for node in lexical_nodes(owner) if isinstance(node, For)
            )


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    inherited = FrozenOrderedSet.of(transferred(tree, values=values))
    for node in walk(tree):
        match node:
            case Call() if count := budget(
                words(node, values=values), values=values
            ):
                yield guided_finding(
                    count,
                    rule=SHARED_CPU_RESERVATION,
                    message="The job limit takes the whole machine count without a shared reservation",
                    guide=GUIDE,
                )
            case For() if node not in inherited and private_pool(
                node, values=values
            ):
                yield guided_finding(
                    node,
                    rule=SHARED_CPU_RESERVATION,
                    message="This numbered CPU lock pool can reserve the same slots as another check",
                    guide=GUIDE,
                )
            case _:
                pass
