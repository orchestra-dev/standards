from contextlib import suppress
from contextvars import ContextVar
from dataclasses import field, replace
from functools import partial
from json import dumps
from os import getpid
from pathlib import Path
from secrets import token_hex
from time import time_ns
from typing import Final, Literal, Never, final
lazy from collections.abc import Callable

from std.collections import FrozenList, FrozenOrderedDict
from std.effect import Failed, Span, Succeeded, effect
from std.record import record, stateful
from std.result import Ok
from std.runtime import NestedRunError, run
from std.telemetry import TELEMETRY, written
lazy from std.codec import JsonValue
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.effect import Attribute, TracerPort
lazy from std.result import Result

from checks.base.values import status_name
from checks.plan.selection import declared_status
from checks.plan.stream import rendered_key
from checks.runtime.git import origin_of, top
from checks.runtime.publication import published
lazy from checks.base.git_index import GitFailure
lazy from checks.base.values import Verdict
lazy from checks.plan.results import RunStatus
lazy from checks.plan.selection import Scoped
lazy from checks.runtime.git import Repository
lazy from checks.runtime.package import Run


def resource(
    run: Run,
    *,
    repo: Result[Repository, GitFailure],
) -> FrozenOrderedDict[str, str]:
    project = run.project
    match repo:
        case Ok(found):
            root = top(found)
            location, *_ = origin_of(found).partition("?")
            origin, *_ = location.partition("#")
            name = (
                Path(origin.rstrip("/")).name.removesuffix(".git") or root.name
            )
            part = project.relative_to(root).as_posix()
        case _:
            name = project.name
            part = "."
    return FrozenOrderedDict.of({
        "repo": name,
        "part": part,
        "language": run.package.language,
    })


def point(
    count: int,
    *,
    attributes: OrderedMapping[str, str],
    at: int,
) -> JsonValue:
    return FrozenOrderedDict[str, JsonValue].of({
        "asInt": str(count),
        "timeUnixNano": str(at),
        "attributes": FrozenList(
            FrozenOrderedDict[str, JsonValue].of({
                "key": name,
                "value": FrozenOrderedDict.of({"stringValue": value}),
            })
            for name, value in attributes.items()
        ),
    })


def write(
    started: Run,
    *,
    repo: Result[Repository, GitFailure],
    survivors: OrderedMapping[str, int],
) -> None:
    attributes = resource(started, repo=repo)
    at = time_ns()
    points = FrozenList(
        point(
            count,
            attributes=FrozenOrderedDict.of({
                **attributes,
                "function": function,
            }),
            at=at,
        )
        for function, count in survivors.items()
    )
    gauge = FrozenOrderedDict.of({"dataPoints": points})
    metric = FrozenOrderedDict[str, JsonValue].of({
        "name": "mutation.survivors",
        "gauge": gauge,
    })
    scope = FrozenOrderedDict.of({"metrics": FrozenList((metric,))})
    batch = FrozenOrderedDict.of({"scopeMetrics": FrozenList((scope,))})
    payload = FrozenOrderedDict.of({"resourceMetrics": FrozenList((batch,))})
    root = root_of(started)
    path = root / "standards" / f"metrics-{getpid()}.jsonl"
    line = dumps(payload, separators=(",", ":"), default=dict) + "\n"
    append = published(path, data=line.encode(), mode="append")
    _ = run(append, core_limit=1)


type Ending = Literal["completed", "timeout"]


@final
@record
class Interval:
    started_ns: int
    ended_ns: int
    ending: Ending


@final
@stateful
class Trace:
    trace_id: str
    run_id: str
    spans: FrozenList[Span] = field(default_factory=FrozenList)
    check: Interval | None = None
    outcome: RunStatus = "error"


_active: Final[ContextVar[Trace | None]] = ContextVar(
    "standards_trace", default=None
)


def opening_check() -> int | None:
    if not (trace := _active.get()):
        return None
    _ = _active.set(replace(trace, check=None))
    return time_ns()


def ended_check(started_ns: int, *, ending: Ending = "completed") -> None:
    if not (trace := _active.get()):
        return
    interval = Interval(
        started_ns=started_ns, ended_ns=time_ns(), ending=ending
    )
    _ = _active.set(replace(trace, check=interval))


def attribute_value(values: OrderedSequence[str | None]) -> str:
    match values:
        case [single]:
            return single or ""
        case _:
            return dumps(values, separators=(",", ":"))


def checked(
    run: Run,
    *,
    check: str,
    scopes: OrderedSequence[Scoped],
    verdict: Verdict,
) -> None:
    trace = _active.get()
    if not trace or not trace.check:
        return
    executed = FrozenList(
        scope for scope in scopes if scope.scope not in verdict.unrun
    )
    spans = check_spans(
        trace,
        executed,
        language=run.package.language,
        check=check,
        verdict=verdict,
    )
    _ = _active.set(replace(trace, spans=trace.spans + spans, check=None))


def check_spans(
    trace: Trace,
    scopes: OrderedSequence[Scoped],
    *,
    language: str,
    check: str,
    verdict: Verdict,
) -> FrozenList[Span]:
    interval = trace.check
    if not interval or not scopes:
        return FrozenList()
    outcome = (
        "failed"
        if interval.ending == "timeout"
        else status_name(declared_status(verdict))
    )
    attributes: FrozenOrderedDict[str, Attribute] = FrozenOrderedDict.of({
        "language": language,
        "check": check,
        "scope": attribute_value(FrozenList(scope.scope for scope in scopes)),
        "key": attribute_value(
            FrozenList(rendered_key(scope.keys) for scope in scopes)
        ),
        "outcome": outcome,
        "findings": len(verdict.findings),
    })
    ending = (
        Failed(error_type="CheckFailed") if outcome == "failed" else Succeeded()
    )
    return FrozenList((
        Span(
            trace_id=trace.trace_id,
            span_id=token_hex(8),
            parent_id=trace.run_id,
            name="check",
            started_ns=interval.started_ns,
            ended_ns=interval.ended_ns,
            ending=ending,
            attributes=attributes,
        ),
    ))


@effect
async def exported(
    port: TracerPort,
    *,
    spans: OrderedSequence[Span],
) -> Result[None, Never]:
    for span in spans:
        _ = await port(span)
    return Ok(None)


def flush(root: Path, *, spans: OrderedSequence[Span]) -> None:
    with suppress(OSError, NestedRunError):
        _ = (
            written("standards", root=root) >> partial(exported, spans=spans)
        ) > run


def traced[T](
    work: Callable[[], T],
    *,
    run: Run,
    status_of: Callable[[T], RunStatus],
) -> T:
    trace = Trace(trace_id=token_hex(16), run_id=token_hex(8))
    started = time_ns()
    with _active.set(trace):
        try:
            result = work()
            completed = _active.get() or trace
            outcome = status_of(result)
            _ = _active.set(replace(completed, outcome=outcome))
            return result
        finally:
            publish(
                run,
                trace=_active.get() or trace,
                started=started,
            )


def publish(run: Run, *, trace: Trace, started: int) -> None:
    parent = Span(
        trace_id=trace.trace_id,
        span_id=trace.run_id,
        parent_id=None,
        name="run",
        started_ns=started,
        ended_ns=time_ns(),
        ending=Succeeded()
        if trace.outcome == "passed"
        else Failed(error_type="RunFailed"),
        attributes=FrozenOrderedDict.of({
            "language": run.package.language,
            "outcome": trace.outcome,
        }),
    )
    flush(root_of(run), spans=trace.spans + FrozenList((parent,)))


def root_of(run: Run) -> Path:
    return Path(
        run.environment.get("HOME") or Path.home()
    ) / TELEMETRY.relative_to("~")
