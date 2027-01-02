from typing import Annotated

from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.record import record
from std.schema import Pattern, camel, keyed


@record
class TelemetryAttribute:
    key: str
    value: FrozenOrderedDict[str, str | float]


@record
class TelemetryStatus:
    code: int


type TraceId = Annotated[str, Pattern(regex=r"^[0-9a-f]{32}$")]


type SpanId = Annotated[str, Pattern(regex=r"^[0-9a-f]{16}$")]


@keyed(camel)
@record
class TelemetrySpan:
    name: str
    trace_id: TraceId
    span_id: SpanId
    parent_span_id: SpanId | None = None
    start_time_unix_nano: str
    end_time_unix_nano: str
    attributes: FrozenList[TelemetryAttribute]
    status: TelemetryStatus


@record
class TelemetryScope:
    spans: FrozenList[TelemetrySpan]


@keyed(camel)
@record
class TelemetryResource:
    resource: FrozenOrderedDict[str, FrozenList[TelemetryAttribute]]
    scope_spans: FrozenList[TelemetryScope]


@keyed(camel)
@record
class TelemetryRequest:
    resource_spans: FrozenList[TelemetryResource]


@keyed(camel)
@record
class GaugePoint:
    attributes: FrozenList[TelemetryAttribute]
    as_int: str | None = None
    as_double: float | None = None
    time_unix_nano: str


@keyed(camel)
@record
class Gauge:
    data_points: FrozenList[GaugePoint]


@record
class NamedGauge:
    name: str
    gauge: Gauge


@record
class MetricScope:
    metrics: FrozenList[NamedGauge]


@keyed(camel)
@record(unknown="ignore")
class MetricResource:
    scope_metrics: FrozenList[MetricScope]


@keyed(camel)
@record
class MetricRequest:
    resource_metrics: FrozenList[MetricResource]


def attribute_value(item: TelemetryAttribute) -> str:
    [text] = item.value.values()
    return str(text)


def attributes(span: TelemetrySpan | GaugePoint) -> OrderedMapping[str, str]:
    return FrozenOrderedDict.of_pairs(
        (item.key, attribute_value(item)) for item in span.attributes
    )
