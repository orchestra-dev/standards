from ast import (
    AsyncFunctionDef,
    BinOp,
    Call,
    FunctionDef,
    GeneratorExp,
    RShift,
    Yield,
    YieldFrom,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules import (
    declared_types,
    host_paths,
    std_api,
    step_composition,
)
from standards_python.rules.catalog import ONE_SHOT_PIPELINE_INPUT
from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding
lazy from standards_python.rules.local_values import LocalValues

GUIDE: Final = Guided(
    note=(
        "create the iterator on each run inside a step, such as"
        " `parse_report = step(numbered) >> each(parse_line)` and `report >> parse_report`."
        " For incremental reads create it inside an `@stream` source."
        " Use `FrozenList(rows)` once only for a finite snapshot shared across runs."
        " Buffering changes memory use, timing and early termination"
    ),
    topic=Topic.COLLECTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({ONE_SHOT_PIPELINE_INPUT: GUIDE})
ITERATORS: Final = FrozenOrderedSet((
    "typing.Iterator",
    "typing.AsyncIterator",
    "typing.Generator",
    "typing.AsyncGenerator",
))
CONSTRUCTORS: Final = FrozenOrderedSet((
    "builtins.iter",
    "builtins.aiter",
    "builtins.enumerate",
    "builtins.map",
    "builtins.zip",
    "builtins.filter",
    "builtins.reversed",
))
OPERATIONS: Final = FrozenOrderedSet((
    std_api.PIPELINE,
    "std.stream.PipelineWriter",
))
FACTORIES: Final = (
    OPERATIONS
    | host_paths.FILE_STEPS
    | FrozenOrderedSet((
        step_composition.STEP,
        host_paths.WRITER,
        "std.stream.each",
    ))
)


def iterator_factory(call: Call, *, kinds: SymbolKinds) -> bool:
    if (owner := kinds.resolve(call.func)) is None:
        return False
    match kinds.definition(owner):
        case Defined(node=FunctionDef() | AsyncFunctionDef() as operation):
            if operation.decorator_list:
                return False
            return iterator_type(call, kinds=kinds) or any(
                isinstance(node, (Yield, YieldFrom))
                for node in lexical_nodes(operation)
            )
        case _:
            return iterator_type(call, kinds=kinds)


def iterator_type(node: expr, *, kinds: SymbolKinds) -> bool:
    ref = declared_types.value_type(node, kinds=kinds)
    return ref is not None and qualified(ref.symbol(kinds=kinds)) in ITERATORS


def one_shot(node: expr, *, values: LocalValues) -> bool:
    kinds = values.kinds
    match source := values.origin(node):
        case GeneratorExp():
            return True
        case Call(func=callee):
            return (
                values.target(callee) in CONSTRUCTORS
                or iterator_factory(source, kinds=kinds)
                or (source is not node and iterator_type(node, kinds=kinds))
            )
        case _:
            return iterator_type(source, kinds=kinds) or (
                source is not node and iterator_type(node, kinds=kinds)
            )


def entry(node: expr, *, values: LocalValues) -> bool:
    target = values.origin(node)
    kinds = values.kinds
    operation = values.target(target)
    match target:
        case _ if (
            operation in host_paths.PATH_STEPS or operation == std_api.PIPE
        ):
            return True
        case Call(func=build) if values.target(build) in FACTORIES:
            return True
        case _:
            pass
    if owner := kinds.resolve(target):
        match kinds.definition(owner):
            case Defined(node=FunctionDef(decorator_list=[outer, *_])):
                return (
                    qualified(kinds.resolve(outer, module=owner.module))
                    == step_composition.STEP
                )
            case _:
                pass
    ref = declared_types.value_type(node, kinds=kinds)
    return ref is not None and qualified(ref.symbol(kinds=kinds)) in OPERATIONS


def starts(tree: Module, *, values: LocalValues) -> Iterator[expr]:
    for node in walk(tree):
        match node:
            case Call(func=callee, args=[source], keywords=[]) if (
                values.target(values.origin(callee)) == std_api.STREAMED
            ):
                yield source
            case BinOp(left=source, op=RShift(), right=target) if (
                not isinstance(source, BinOp) and entry(target, values=values)
            ):
                yield source
            case _:
                pass


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    for source in starts(tree, values=values):
        if one_shot(source, values=values):
            yield guided_finding(
                source,
                rule=ONE_SHOT_PIPELINE_INPUT,
                message="a one-shot iterator cannot start a reusable std pipeline",
                guide=GUIDE,
            )
