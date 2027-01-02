from typing import Final, Literal, assert_never
lazy from collections.abc import Iterable

from librarian.core.verification import ScopeName
from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
lazy from librarian.core.keys import Key
lazy from std.collections import OrderedCollection

from checks.base.values import status_name
lazy from checks.base import values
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

FAILING: Final[FrozenOrderedSet[Status]] = FrozenOrderedSet(
    "failed", "unproven"
)
EXIT_CODES: Final[FrozenList[RunStatus]] = FrozenList(
    "passed", "failed", "error"
)


@record
class Logged:
    log: str


@record
class Judged:
    status: values.Status


@record
class LoggedRun:
    status: values.Status
    logged: Logged


@record
class Recorded: ...


@record
class Recalled: ...


@record
class Unproven: ...


type Decision = Judged | LoggedRun | Recorded | Recalled | Unproven


@record
class CheckResult:
    kind: Kind
    language: str
    check: str
    scope: ScopeName
    keys: FrozenList[Key]
    decision: Decision
    findings: FrozenList[Finding]


def run_status(
    statuses: Iterable[Status],
    *,
    errors: OrderedCollection[str],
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
