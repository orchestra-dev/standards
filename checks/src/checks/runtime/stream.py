from dataclasses import asdict
from json import dumps
from typing import Final, Literal, assert_never, final
lazy from collections.abc import Callable, Sequence

from std.decode import closed_record
from std.record import record

from checks.base.values import reason_of
from checks.plan.results import (
    CheckResult,
    CommandCheckResult,
    Decision,
    Judged,
    Kind,
    LanguageCheckResult,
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
@closed_record
@record
class CheckLine:
    language: str
    kind: Kind
    check: str
    scope: str
    key: str | None
    status: Status
    reason: Reason | None
    logged: Logged | None
    findings: Sequence[Finding]
    record: Literal["check"] = "check"


@final
@closed_record
@record
class Indexing:
    refreshes: int = 0
    seconds: float = 0.0


@final
@closed_record
@record
class RunResult:
    status: RunStatus
    errors: Sequence[str]
    logs: str
    indexing: Indexing
    record: Literal["run"] = "run"


def kind_of(result: CheckResult) -> Kind:
    match result:
        case LanguageCheckResult():
            return "check"
        case CommandCheckResult():
            return "command"
        case _:
            assert_never(result)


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


def check_line(result: CheckResult) -> CheckLine:
    return CheckLine(
        language=result.language,
        kind=kind_of(result),
        check=result.check,
        scope=result.scope,
        key=result.key,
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
