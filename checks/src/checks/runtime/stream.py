from dataclasses import asdict
from json import dumps
from typing import Final, Literal, assert_never, final
lazy from collections.abc import Callable, Iterable

from std.collections import FrozenList
from std.record import record
lazy from librarian.core.keys import Key

from checks.base.values import ScopeName, reason_of
from checks.plan.results import (
    CheckResult,
    Decision,
    Judged,
    Kind,
    Logged,
    LoggedRun,
    Recalled,
    Recorded,
    RunStatus,
    Status,
    Unproven,
    status_of,
)
lazy from checks.base.values import Finding, Reason

COMPACT: Final = (",", ":")


@final
@record
class CheckLine:
    language: str
    kind: Kind
    check: str
    scope: ScopeName
    key: str | None
    status: Status
    reason: Reason | None
    logged: Logged | None
    findings: FrozenList[Finding]
    record: Literal["check"] = "check"


@final
@record
class Indexing:
    refreshes: int = 0
    seconds: float = 0.0


@final
@record
class RunResult:
    status: RunStatus
    errors: FrozenList[str]
    logs: str
    indexing: Indexing
    record: Literal["run"] = "run"


def reason_in(decision: Decision) -> Reason | None:
    match decision:
        case Judged(status=status) | LoggedRun(status=status):
            return reason_of(status)
        case Recorded() | Recalled() | Unproven():
            return None
        case _:
            assert_never(decision)


def logged_in(decision: Decision) -> Logged | None:
    match decision:
        case LoggedRun(logged=logged):
            return logged
        case Judged() | Recorded() | Recalled() | Unproven():
            return None
        case _:
            assert_never(decision)


def rendered_key(keys: Iterable[Key]) -> str | None:
    return " ".join(keys) or None


def check_line(result: CheckResult) -> CheckLine:
    return CheckLine(
        language=result.language,
        kind=result.kind,
        check=result.check,
        scope=result.scope,
        key=rendered_key(result.keys),
        status=status_of(result.decision),
        reason=reason_in(result.decision),
        logged=logged_in(result.decision),
        findings=result.findings,
    )


def emit(
    write: Callable[[str], object],
    *,
    record: CheckLine | RunResult,
) -> None:
    _ = write(f"{dumps(asdict(record), separators=COMPACT, default=str)}\n")
