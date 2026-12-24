from dataclasses import replace
from pathlib import Path
from typing import Annotated, final
lazy from collections.abc import Iterator

from standards_testkit.fakes import Spy, check
from standards_testkit.helpers import decode_json
from standards_testkit.runner import (
    FakeLanguage,
    host,
    recorded,
    run_fake,
    started,
    synced_run,
    told,
    write,
)
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record
from std.schema import Pattern, camel, keyed

from checks.base.values import Passed, Verdict
from checks.plan.budget import CheckTimeoutError
from checks.plan.declaration import Check, Definition, PerDefinition
from checks.plan.selection import Selection
from checks.plan.units import Matching, PerMutant, Units
from checks.runtime.runner import defer
from tests.runner_data import (
    FAIL,
    MUTATE,
    case_check,
    is_lib_py,
    recorded_tests,
    write_tested,
)
lazy from checks.plan.declaration import Context


def telemetry_lines(home: Path) -> Iterator[TelemetrySpan]:
    target = home / ".local/share/telemetry/standards"
    return (
        span
        for path in target.glob("traces-*.jsonl")
        for span in spans_from(path)
    )


def spans_from(path: Path) -> Iterator[TelemetrySpan]:
    return (
        span
        for line in path.read_text(encoding="utf-8").splitlines()
        for span in spans_in(line)
    )


def spans_in(line: str) -> Iterator[TelemetrySpan]:
    request = decode_json(line, schema=TelemetryRequest)
    return (
        span
        for resource in request.resource_spans
        for span in resource_spans(resource)
    )


def resource_spans(resource: TelemetryResource) -> Iterator[TelemetrySpan]:
    return (span for scope in resource.scope_spans for span in scope.spans)


@final
@record
class TelemetryAttribute:
    key: str
    value: FrozenOrderedDict[str, str]


@final
@record
class TelemetryStatus:
    code: int


type TraceId = Annotated[str, Pattern(regex=r"^[0-9a-f]{32}$")]


type SpanId = Annotated[str, Pattern(regex=r"^[0-9a-f]{16}$")]


@final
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


@final
@record
class TelemetryScope:
    spans: FrozenList[TelemetrySpan]


@final
@keyed(camel)
@record
class TelemetryResource:
    resource: FrozenOrderedDict[str, FrozenList[TelemetryAttribute]]
    scope_spans: FrozenList[TelemetryScope]


@final
@keyed(camel)
@record
class TelemetryRequest:
    resource_spans: FrozenList[TelemetryResource]


@final
@keyed(camel)
@record
class GaugePoint:
    attributes: FrozenList[TelemetryAttribute]
    as_int: str | None = None
    as_double: float | None = None
    time_unix_nano: str


@final
@keyed(camel)
@record
class Gauge:
    data_points: FrozenList[GaugePoint]


@final
@record
class NamedGauge:
    name: str
    gauge: Gauge


@final
@record
class MetricScope:
    metrics: FrozenList[NamedGauge]


@final
@keyed(camel)
@record(unknown="ignore")
class MetricResource:
    scope_metrics: FrozenList[MetricScope]


@final
@keyed(camel)
@record
class MetricRequest:
    resource_metrics: FrozenList[MetricResource]


def attribute_value(item: TelemetryAttribute) -> str:
    (text,) = item.value.values()
    return text


def attributes(span: TelemetrySpan | GaugePoint) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (item.key, attribute_value(item)) for item in span.attributes
    )


def test_survivor_gauges_keep_the_function_and_zero_counts(work: Path) -> None:
    home = work / "home"
    environment = FrozenOrderedDict.of({"HOME": str(home)})

    @defer
    def measured(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert not selected
        counts = FrozenOrderedDict.of({"a.py::f": 3, "a.py::g": 0})
        return Verdict(status=Passed(), survivors=counts)

    mutation = Check(name="mutation", run=measured, checkers=FrozenList())
    found = run_fake(
        work, fake=(mutation,), selection=MUTATE, environment=environment
    )
    assert found.status == 0
    target = home / ".local/share/telemetry/standards"
    (path,) = target.glob("metrics-*.jsonl")
    request = decode_json(
        path.read_text(encoding="utf-8"), schema=MetricRequest
    )
    (resource,) = request.resource_metrics
    (scope,) = resource.scope_metrics
    (reading,) = scope.metrics
    assert reading.name == "mutation.survivors"
    first, last = reading.gauge.data_points
    assert (first.as_int, last.as_int) == ("3", "0")
    assert first.time_unix_nano == last.time_unix_nano
    assert attributes(first) == FrozenOrderedDict.of({
        "repo": "project",
        "part": ".",
        "language": "python",
        "function": "a.py::f",
    })
    assert attributes(last).get("function") == "a.py::g"


def test_executed_checks_are_children_of_a_failed_run(work: Path) -> None:
    environment = FrozenOrderedDict.of({"HOME": str(work / "home")})
    found = run_fake(
        work,
        fake=(check("format"), check("lint", command=FAIL)),
        environment=environment,
    )
    (passed, failed, parent) = telemetry_lines(work / "home")
    assert found.status == 1
    assert (parent.name, parent.status.code) == ("run", 2)
    assert attributes(parent).get("outcome") == "failed"
    for child in (passed, failed):
        assert child.name == "check"
        assert child.parent_span_id == parent.span_id
        assert child.trace_id == parent.trace_id
        assert int(parent.start_time_unix_nano) <= int(
            child.start_time_unix_nano
        )
        assert int(child.end_time_unix_nano) <= int(parent.end_time_unix_nano)
    (format_result,) = found.of("format")
    assert attributes(passed) == FrozenOrderedDict.of({
        "language": "python",
        "repo": "project",
        "part": ".",
        "kind": "check",
        "units": "1",
        "check": "format",
        "scope": ".",
        "key": format_result.key,
        "outcome": "passed",
        "findings": "0",
    })
    assert attributes(failed).get("outcome") == "failed"
    error_status = 2
    assert failed.status.code == error_status


def test_recalled_and_declared_checks_emit_no_execution_span(
    work: Path,
) -> None:
    environment = FrozenOrderedDict.of({"HOME": str(work / "home")})
    declared = Check(
        name="declared", run=Verdict(status=Passed()), checkers=FrozenList()
    )
    checks = (check("lint"), declared)
    first = run_fake(work, fake=checks, environment=environment)
    second = run_fake(work, fake=checks, environment=environment)
    assert (first.status, second.status) == (0, 0)
    assert FrozenList(span.name for span in telemetry_lines(work / "home")) == (
        "check",
        "run",
        "run",
    )


def test_telemetry_storage_failure_does_not_prevent_verifying_a_pass(
    work: Path,
) -> None:
    home = work / "home"
    blocked = home / ".local/share/telemetry"
    write(blocked, text="file in place of the telemetry directory")
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    checks = (check("lint"),)
    completed = run_fake(work, fake=checks, environment=environment)
    blocked.unlink()
    proof = run_fake(
        work,
        fake=checks,
        selection=Selection(mode="verify"),
        environment=environment,
    )
    assert (completed.status, proof.status) == (0, 0)
    assert FrozenList(proof.statuses()) == (("lint", ".", "recorded"),)
    assert not blocked.exists()


def test_each_unaudited_execution_has_its_own_batch_span(
    work: Path,
) -> None:
    write_tested(work / "project")
    home = work / "home"
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    given = Spy[FrozenList[str]]()
    tests = case_check(given, failing=Spy[str]())
    first = run_fake(work, fake=(tests,), environment=environment)
    again = run_fake(work, fake=(tests,), environment=environment)
    assert (first.status, again.status) == (0, 0)
    actual, repeated = given.seen()
    assert repeated == actual
    assert actual == ("tests/test_a.py::test_f", "tests/test_b.py::test_g")
    (child, parent, retry, rerun) = telemetry_lines(home)
    assert (child.name, parent.name, retry.name, rerun.name) == (
        "check",
        "run",
        "check",
        "run",
    )
    assert (
        attributes(child).get("scope")
        == '["tests/test_a.py::test_f","tests/test_b.py::test_g"]'
    )
    expected = FrozenList(each.key for each in first.checks)
    observed = decode_json(
        attributes(child).get("key", ""), schema=FrozenList[str | None]
    )
    assert observed == expected


@defer
def split_on_timeout(
    _: Context,
    *,
    definitions: OrderedSequence[Definition],
) -> Verdict:
    match definitions:
        case [_, _, *_]:
            raise CheckTimeoutError(ended=FrozenList())
        case _:
            return Verdict(status=Passed())


def test_a_completed_batch_without_individual_timings_executes_once(
    work: Path,
) -> None:
    write_tested(work / "project")
    recorded_tests(work / "project")
    elapsed = Spy[int]()

    def clock() -> float:
        return sum(elapsed.seen(), 0.0)

    @defer
    def mutated(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        assert len(definitions) == 2
        elapsed.record(413)
        return Verdict(status=Passed())

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=mutated),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py)),
        ),
    )
    begun = started(
        work,
        fake=FakeLanguage(declared=FrozenList((mutation,))),
        selection=MUTATE,
    )
    kept = replace(host(work), clock=clock)
    found = told(work, status=synced_run(begun, kept=kept))
    assert elapsed.seen() == (413,)
    assert FrozenList(found.statuses()) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "passed"),
    )
    assert not recorded(work)


def test_a_timed_out_batch_and_its_retries_each_have_a_span(work: Path) -> None:
    project = work / "project"
    write_tested(project)
    recorded_tests(project)
    mutation = Check(
        name="mutation",
        run=PerDefinition(run=split_on_timeout),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py)),
        ),
    )
    home = work / "home"
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    found = run_fake(
        work, fake=(mutation,), selection=MUTATE, environment=environment
    )
    (combined, first, last, parent) = telemetry_lines(home)
    assert found.status == 0
    assert parent.name == "run"
    assert attributes(combined).get("scope") == '["lib.py::f","lib.py::g"]'
    assert attributes(combined).get("outcome") == "failed"
    assert attributes(first).get("outcome") == "passed"
    assert attributes(last).get("outcome") == "passed"


def test_only_measured_functions_emit_scope_timings(work: Path) -> None:
    write_tested(work / "project")
    recorded_tests(work / "project")

    @defer
    def measured(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        first, _second = definitions
        return Verdict(
            status=Passed(),
            duration_by_scope=FrozenOrderedDict(((first.scope, 413),)),
        )

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=measured),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py))
        ),
    )
    home = work / "home"
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    found = run_fake(
        work, fake=(mutation,), selection=MUTATE, environment=environment
    )
    assert found.status == 0
    child, _ = telemetry_lines(home)
    assert attributes(child).get("units") == "2"
    assert attributes(child).get("scope_seconds") == '{"lib.py::f":413}'
    assert attributes(child).get("outcome") == "passed"
