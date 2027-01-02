from contextlib import suppress
from contextvars import ContextVar
from functools import partial
from json import dumps
from pathlib import Path
from secrets import token_hex
from time import time_ns
from typing import Final, Never
lazy from collections.abc import Callable

from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import Failed, Span, Succeeded, do, effect
from std.record import amend, field, record, stateful, to
from std.result import Ok
from std.runtime import NestedRunError, run
from std.stream import streamed
from std.telemetry import TELEMETRY, gauge, write_metrics, written
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.effect import (
    Attribute,
    Clock,
    Effect,
    Environment,
    Scope,
    Steps,
    TracerPort,
    Unset,
)
lazy from std.result import Result
lazy from std.schema import Malformed
lazy from std.telemetry import Metric

from checks.base.values import status_name
from checks.plan.results import EXIT_CODES
from checks.plan.selection import declared_status
from checks.plan.stream import rendered_key
from checks.runtime.git import origin_of, repository, top
lazy from checks.base.git_index import GitFailure
lazy from checks.base.values import Verdict
lazy from checks.plan.host import Shell
lazy from checks.plan.package import Run
lazy from checks.plan.results import Kind, RunStatus
lazy from checks.plan.selection import Mode, Scoped
lazy from checks.runtime.git import Repository

type Unmeasured = OSError | Malformed | Unset
type Services = Clock | Environment | Scope


def location(
    project: Path,
    *,
    repo: Result[Repository, GitFailure],
) -> tuple[str, str]:
    match repo:
        case Ok(found):
            root = top(found)
            url, *_ = origin_of(found).partition("?")
            origin, *_ = url.partition("#")
            name = Path(origin.rstrip("/")).name.removesuffix(".git")
            return name or root.name, project.relative_to(root).as_posix()
        case _:
            return project.name, "."


def resource(
    run: Run,
    *,
    repo: Result[Repository, GitFailure],
) -> FrozenOrderedDict[str, str]:
    name, part = location(run.project, repo=repo)
    return FrozenOrderedDict.of({
        "repo": name,
        "part": part,
        "language": run.package.language,
    })


def elapsed(
    shell: Shell,
    *,
    mode: Mode,
    scope: str,
    seconds: float,
    status: int,
) -> None:
    name, _ = location(shell.folder, repo=repository(shell.folder))
    outcome = next(
        (name for code, name in enumerate(EXIT_CODES) if code == status),
        "error",
    )
    attributes = FrozenOrderedDict.of({
        "repo": name,
        "mode": mode,
        "scope": scope,
        "outcome": outcome,
    })
    reading = gauge("checks.elapsed", seconds, attributes=attributes)
    output = write_metrics("standards", root=root_of(shell))
    with suppress(OSError, NestedRunError):
        _ = streamed((reading,)) ^ output > run(core_limit=1)


def phase(shell: Shell, *, mode: Mode, name: str, seconds: float) -> None:
    repo, _ = location(shell.folder, repo=repository(shell.folder))
    attributes = FrozenOrderedDict.of({
        "repo": repo,
        "mode": mode,
        "phase": name,
    })
    reading = gauge("checks.phase", seconds, attributes=attributes)
    output = write_metrics("standards", root=root_of(shell))
    with suppress(OSError, NestedRunError):
        _ = streamed((reading,)) ^ output > run(core_limit=1)


def write(
    started: Run,
    *,
    repo: Result[Repository, GitFailure],
    survivors: OrderedMapping[str, int],
) -> Effect[object, Unmeasured, Services]:
    attributes = resource(started, repo=repo)

    def survivor(item: tuple[str, int]) -> Metric:
        function, count = item
        tags = attributes | FrozenOrderedDict.of({"function": function})
        return gauge("mutation.survivors", count, attributes=tags)

    readings = streamed(survivors.items()) >> survivor
    return readings ^ write_metrics("standards", root=root_of(started))


@record
class Interval:
    started_ns: int
    ended_ns: int


@record
class Spent:
    prepare_seconds: float = 0
    plan_seconds: float = 0
    checks_seconds: float = 0
    recheck_seconds: float = 0
    units_run: int = 0
    units_reused: int = 0


@stateful
class Trace:
    trace_id: str
    run_id: str
    tags: FrozenOrderedDict[str, str]
    spans: FrozenList[Span] = field(default_factory=FrozenList)
    check: Interval | None = None
    outcome: RunStatus = "error"
    phases: FrozenOrderedDict[str, Attribute] = FrozenOrderedDict()


_active: Final[ContextVar[Trace | None]] = ContextVar(
    "standards_trace", default=None
)


def opening_check() -> int | None:
    if not (trace := _active.get()):
        return None
    _ = _active.set(amend(trace, to(Trace, check=None)))
    return time_ns()


def ended_check(started_ns: int) -> None:
    if not (trace := _active.get()):
        return
    interval = Interval(started_ns=started_ns, ended_ns=time_ns())
    _ = _active.set(amend(trace, to(Trace, check=interval)))


def timed_check(interval: Interval | None) -> None:
    if trace := _active.get():
        _ = _active.set(amend(trace, to(Trace, check=interval)))


def spent(
    spending: Spent,
    *,
    execute_seconds: float,
    refresh_seconds: float | None,
) -> None:
    if not (trace := _active.get()):
        return
    refresh = refresh_seconds or 0
    known = spending.checks_seconds + spending.recheck_seconds + refresh
    seconds = FrozenOrderedDict.of({
        "prepare_seconds": spending.prepare_seconds,
        "plan_seconds": spending.plan_seconds,
        "checks_seconds": spending.checks_seconds,
        "refresh_seconds": refresh,
        "recheck_seconds": spending.recheck_seconds,
        "settle_seconds": max(execute_seconds - known, 0),
    })
    phases: FrozenOrderedDict[str, Attribute] = FrozenOrderedDict.of_pairs(
        (name, round(value, 3)) for name, value in seconds.items()
    ) | FrozenOrderedDict.of({
        "units_run": spending.units_run,
        "units_reused": spending.units_reused,
    })
    _ = _active.set(amend(trace, to(Trace, phases=phases)))


def attribute_value(values: OrderedSequence[str | None]) -> str:
    match values:
        case [single]:
            return single or ""
        case _:
            return dumps(values, separators=(",", ":"))


def checked(
    *,
    kind: Kind,
    check: str,
    scopes: OrderedSequence[Scoped],
    verdict: Verdict,
) -> None:
    trace = _active.get()
    if not trace or not trace.check:
        return
    executed = FrozenList.of(
        scope for scope in scopes if scope.scope not in verdict.unrun
    )
    spans = check_spans(
        trace,
        executed,
        kind=kind,
        check=check,
        verdict=verdict,
    )
    _ = _active.set(
        amend(trace, to(Trace, spans=trace.spans + spans, check=None))
    )


def scope_timings(
    scopes: OrderedSequence[Scoped],
    *,
    verdict: Verdict,
) -> FrozenOrderedDict[str, str]:
    timings: FrozenOrderedDict[str, int] = FrozenOrderedDict.of_pairs(
        (item.scope, seconds)
        for item in scopes
        if (seconds := verdict.duration_by_scope.get(item.scope)) is not None
    )
    if timings:
        match Json.render(timings):
            case Ok(text):
                return FrozenOrderedDict.of({"scope_seconds": text})
            case _:
                pass
    return FrozenOrderedDict()


def check_spans(
    trace: Trace,
    scopes: OrderedSequence[Scoped],
    *,
    kind: Kind,
    check: str,
    verdict: Verdict,
) -> FrozenList[Span]:
    interval = trace.check
    if not interval or not scopes:
        return FrozenList()
    outcome = status_name(declared_status(verdict))
    attributes: FrozenOrderedDict[str, Attribute] = FrozenOrderedDict.of({
        **trace.tags,
        **scope_timings(scopes, verdict=verdict),
        "kind": kind,
        "units": len(scopes),
        "check": check,
        "scope": attribute_value(
            FrozenList.of(scope.scope for scope in scopes)
        ),
        "key": attribute_value(
            FrozenList.of(rendered_key(scope.keys) for scope in scopes)
        ),
        "outcome": outcome,
        "findings": len(verdict.findings),
    })
    ending = (
        Failed(error_type="CheckFailed") if outcome == "failed" else Succeeded()
    )
    return FrozenList(
        Span(
            trace_id=trace.trace_id,
            span_id=token_hex(8),
            parent_id=trace.run_id,
            name="check",
            started_ns=interval.started_ns,
            ended_ns=interval.ended_ns,
            ending=ending,
            attributes=attributes,
        )
    )


@effect
async def exported(
    port: TracerPort,
    *,
    spans: OrderedSequence[Span],
) -> Result[None, Never]:
    for span in spans:
        _ = await port(span)
    return Ok(None)


def flush(
    root: Path,
    *,
    spans: OrderedSequence[Span],
) -> Effect[None, Never, Scope | Environment]:
    exporting = written("standards", root=root) >> partial(
        exported, spans=spans
    )
    return exporting | Ok(None)


@do
def traced[T, E, R](
    work: Effect[T, E, R],
    *,
    run: Run,
    repo: Result[Repository, GitFailure],
    status_of: Callable[[T], RunStatus],
    started: int,
) -> Steps[T, E, R | Scope | Environment]:
    trace = Trace(
        trace_id=token_hex(16),
        run_id=token_hex(8),
        tags=resource(run, repo=repo),
    )
    with _active.set(trace):
        publishing = published(run, trace=trace, started=started)
        done = yield from noted(work, status_of=status_of).ensuring(publishing)
        return done


@do
def noted[T, E, R](
    work: Effect[T, E, R],
    *,
    status_of: Callable[[T], RunStatus],
) -> Steps[T, E, R]:
    result = yield from work
    if trace := _active.get():
        outcome = status_of(result)
        _ = _active.set(amend(trace, to(Trace, outcome=outcome)))
    return result


@do
def published(
    run: Run,
    *,
    trace: Trace,
    started: int,
) -> Steps[None, Never, Scope | Environment]:
    yield from publish(run, trace=_active.get() or trace, started=started)


def publish(
    run: Run,
    *,
    trace: Trace,
    started: int,
) -> Effect[None, Never, Scope | Environment]:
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
            **trace.tags,
            "outcome": trace.outcome,
            **trace.phases,
        }),
    )
    return flush(root_of(run), spans=trace.spans + FrozenList(parent))


def root_of(run: Run | Shell) -> Path:
    return Path(
        run.environment.get("HOME") or Path.home()
    ) / TELEMETRY.relative_to("~")
