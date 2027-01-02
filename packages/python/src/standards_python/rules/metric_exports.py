from ast import (
    Add,
    AsyncFor,
    Attribute,
    BinOp,
    Call,
    Constant,
    Dict,
    For,
    Name,
    RShift,
    While,
    With,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_python.rules.catalog import METRIC_EXPORT
from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.host_paths import OPEN
from standards_python.rules.local_values import LocalValues
from standards_python.rules.runtime_inputs import inputs
from standards_python.rules.source import (
    Finding,
    dictionary_items,
    guided_finding,
)

GUIDE: Final = Guided(
    note=(
        "when std provides metrics, return a finite batch with"
        ' `streamed(survivors.items()) >> survivor ^ write_metrics("standards")`.'
        " Import streamed from std.stream and the metric operations from std.telemetry."
        ' Build each reading with `gauge("mutation.survivors", count, attributes=tags)`,'
        ' including zeros. Use `counter("checks.runs", delta=1)` only for a nonnegative increment.'
        " Preserve names, attributes and export failure handling. The consumer appends one line"
        " with a shared timestamp after success. Keep cumulative totals distinct from deltas"
        " and use written or Effect.traced for spans"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({METRIC_EXPORT: GUIDE})
APPEND_MODES: Final = FrozenOrderedSet("a", "at", "ab", "a+", "a+t", "a+b")
BATCH: Final = FrozenList[str]("resourceMetrics", "scopeMetrics", "metrics")


def frozen(node: expr, *, values: LocalValues) -> bool:
    match node:
        case Attribute(value=owner, attr="of"):
            return values.target(owner) == "std.collections.FrozenOrderedDict"
        case _:
            return False


def fields(node: expr, *, values: LocalValues) -> OrderedMapping[str, expr]:
    match values.origin(node):
        case Dict() as table:
            return FrozenOrderedDict.of_pairs(
                (key.value, item)
                for key, item in dictionary_items(table)
                if isinstance(key, Constant) and isinstance(key.value, str)
            )
        case Call(func=maker, args=[source]) if frozen(maker, values=values):
            return fields(source, values=values)
        case _:
            return FrozenOrderedDict()


def delta(total: expr, *, values: LocalValues) -> bool:
    props = fields(total, values=values)
    match props.get("aggregationTemporality"), props.get("isMonotonic"):
        case Constant(value=1) as period, Constant(value=True):
            return period.value is not True and "dataPoints" in props
        case _:
            return False


def metric(node: expr, *, values: LocalValues) -> bool:
    props = fields(node, values=values)
    if any(
        key in props for key in ("histogram", "exponentialHistogram", "summary")
    ):
        return False
    match props.get("gauge"), props.get("sum"):
        case gauge, None if gauge is not None:
            return "dataPoints" in fields(gauge, values=values)
        case None, total if total is not None:
            return delta(total, values=values)
        case _:
            return False


def supported(
    node: expr,
    *,
    values: LocalValues,
    levels: OrderedSequence[str] = BATCH,
) -> bool:
    match levels:
        case (key, *rest):
            group = fields(node, values=values).get(key)
            if group is None or not (members := values.sequence(group)):
                return False
            return all(
                supported(item, values=values, levels=FrozenList.of(rest))
                for item in members
            )
        case _:
            return metric(node, values=values)


def serialized(node: expr, *, values: LocalValues) -> expr | None:
    match values.origin(node):
        case (
            Call(func=Attribute(value=line, attr="encode"))
            | BinOp(left=line, op=Add(), right=Constant(value="\n"))
        ):
            return serialized(line, values=values)
        case Call(func=encoder, args=[payload, *_]) if (
            values.target(encoder) == "json.dumps"
        ):
            return payload
        case _:
            return None


def appending(call: Call) -> bool:
    match inputs(call).get("mode"):
        case Constant(value="append"):
            return True
        case _:
            return False


def publication(node: expr, *, values: LocalValues) -> expr | None:
    match node:
        case Call(func=writer) as call if values.target(
            writer
        ) == "checks.runtime.publication.published" and appending(call):
            if data := inputs(call).get("data"):
                return serialized(data, values=values)
        case BinOp(left=line, op=RShift(), right=Call(func=writer) as call) if (
            values.target(writer) == "std.files.write" and appending(call)
        ):
            return serialized(line, values=values)
        case _:
            pass
    return None


def append_handle(node: expr, *, values: LocalValues) -> bool:
    match node:
        case Call(func=opener, args=[_, *args]) as call if (
            values.target(opener) in OPEN
        ):
            pass
        case Call(func=Attribute(attr="open"), args=args) as call:
            pass
        case _:
            return False
    match args:
        case [mode, *_]:
            pass
        case _:
            mode = inputs(call).get("mode")
    return isinstance(mode, Constant) and mode.value in APPEND_MODES


def to_stream(
    call: Call,
    *,
    handle: SymbolFact,
    values: LocalValues,
) -> expr | None:
    match call:
        case Call(func=Attribute(value=stream, attr="write"), args=[line]) if (
            values.kinds.resolve(stream) == handle
        ):
            return serialized(line, values=values)
        case Call(func=writer, args=[batch, stream]) if (
            values.target(writer) == "json.dump"
            and values.kinds.resolve(stream) == handle
        ):
            return batch
        case _:
            return None


def stream_binding(
    node: expr | None,
    *,
    values: LocalValues,
) -> SymbolFact | None:
    return values.kinds.declared(node) if isinstance(node, Name) else None


def streams(node: With, *, values: LocalValues) -> Iterator[tuple[Call, expr]]:
    handles = (
        handle
        for item in node.items
        if append_handle(item.context_expr, values=values)
        and (handle := stream_binding(item.optional_vars, values=values))
    )
    return (
        (call, batch)
        for target in handles
        for call in lexical_nodes(node)
        if isinstance(call, Call)
        and (batch := to_stream(call, handle=target, values=values))
    )


def exported(
    tree: Module,
    *,
    values: LocalValues,
) -> Iterator[tuple[expr, expr]]:
    for node in walk(tree):
        match node:
            case With():
                yield from streams(node, values=values)
            case Call() | BinOp() if batch := publication(node, values=values):
                yield node, batch
            case _:
                pass


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    if not any(
        isinstance(node, Constant) and node.value == "resourceMetrics"
        for node in walk(tree)
    ):
        return
    repeated = FrozenOrderedSet.of(
        item
        for loop in walk(tree)
        if isinstance(loop, (While, For, AsyncFor))
        for item in lexical_nodes(loop)
    )
    for writer, batch in exported(tree, values=values):
        if writer not in repeated and supported(batch, values=values):
            yield guided_finding(
                writer,
                rule=METRIC_EXPORT,
                message="This writer builds and appends a finite OTLP metric batch by hand",
                guide=GUIDE,
            )
