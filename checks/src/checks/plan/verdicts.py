from typing import Final, assert_never
lazy from collections.abc import Iterable

from std.collections import FrozenList
from std.record import amend, to

from checks.base.values import Failed, Flaky, Passed, Reason, Skipped, Verdict
lazy from checks.base.values import Finding

NOT_STARTED: Final = 127
FAILED: Final = Verdict(status=Failed())


def stopped(
    status: int,
    *,
    missing: Verdict,
    failure: Verdict,
    tolerated: int = 0,
) -> Verdict | None:
    match status:
        case _ if status == NOT_STARTED:
            return missing
        case _ if status > tolerated:
            return failure
        case _:
            return None


def verdict_of(status: int, *, findings: Iterable[Finding] = ()) -> Verdict:
    return Verdict(
        status=Passed() if status == 0 else Failed(),
        findings=FrozenList.of(findings),
    )


def exited(
    status: int,
    *,
    missing: Verdict,
    findings: Iterable[Finding] = (),
) -> Verdict:
    if status == NOT_STARTED:
        return missing
    return verdict_of(status, findings=findings)


def explained(verdict: Verdict, *, log: str) -> Verdict:
    match verdict.status:
        case Failed(reason=None) if not verdict.findings:
            *_, ending = (
                "",
                *(line for line in log.splitlines() if line.strip()),
            )
            told = ending.strip()
            return amend(
                verdict,
                to(
                    Verdict,
                    status=Failed(reason=Reason(text=told) if told else None),
                ),
            )
        case Passed() | Failed() | Flaky() | Skipped():
            return verdict
        case _:
            assert_never(verdict.status)
