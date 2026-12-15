from typing import Final, Literal, assert_never, final
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record

from checks.base.values import ScopeName, status_name
lazy from checks.base import values
lazy from checks.base.collections import ReadableCollection
lazy from checks.base.values import Finding

type Kind = Literal["check", "command"]
type Status = Literal[
    "passed",
    "failed",
    "flaky",
    "skipped",
    "recorded",
    "unproven",
]
type RunStatus = Literal["passed", "failed", "error"]

FAILING: Final[FrozenOrderedSet[Status]] = FrozenOrderedSet((
    "failed",
    "unproven",
))
PASSING: Final[FrozenOrderedSet[Status]] = FrozenOrderedSet(("passed", "flaky"))
EXIT_CODES: Final[FrozenList[RunStatus]] = FrozenList((
    "passed",
    "failed",
    "error",
))


@final
@record
class Logged:
    log: str
    seconds: float


@final
@record
class Judged:
    status: values.Status


@final
@record
class LoggedRun:
    status: values.Status
    logged: Logged


@final
@record
class Recorded: ...


@final
@record
class Recalled: ...


@final
@record
class Unproven: ...


type Decision = Judged | LoggedRun | Recorded | Recalled | Unproven


@final
@record
class LanguageCheckResult:
    language: str
    check: str
    scope: ScopeName
    key: str | None
    decision: Decision
    findings: FrozenList[Finding]


@final
@record
class CommandCheckResult:
    language: str
    check: str
    scope: ScopeName
    key: str | None
    decision: Decision
    findings: FrozenList[Finding]


type CheckResult = LanguageCheckResult | CommandCheckResult


def run_status(
    statuses: Iterable[Status],
    *,
    errors: ReadableCollection[str],
) -> RunStatus:
    if errors:
        return "error"
    return (
        "failed" if any(status in FAILING for status in statuses) else "passed"
    )


def exit_code(status: RunStatus) -> int:
    return EXIT_CODES.index(status)


def status_of(decision: Decision) -> Status:
    match decision:
        case Judged(status=status) | LoggedRun(status=status):
            return status_name(status)
        case Recorded():
            return "recorded"
        case Recalled():
            return "failed"
        case Unproven():
            return "unproven"
        case _:
            assert_never(decision)
