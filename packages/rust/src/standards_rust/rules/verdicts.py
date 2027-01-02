from enum import Enum
from typing import Final, assert_never
lazy from collections.abc import Iterable

from checks.base.values import Failed, Flaky, Passed, Reason, Skipped, Verdict
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, to
lazy from checks.base.values import Finding
lazy from std.collections import OrderedMapping

from standards_rust.rules.evidence import NextestStability
from standards_rust.rules.layering import Layers


class RunCompletion(Enum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


LIBRARY_CHECKS: Final = FrozenList("core", "api")
NO_LIBRARIES: Final = Verdict(
    status=Skipped(reason=Reason(text="no libraries")),
)
UNDESCRIBED: Final = Verdict(
    status=Skipped(
        reason=Reason(
            text="no libraries, as the Cargo manifests could not be read",
            fix="make each Cargo.toml parse",
        ),
    ),
)


def libraries_of(layered: Layers | Verdict) -> FrozenList[str]:
    return layered.libraries if isinstance(layered, Layers) else FrozenList()


def every(verdict: Verdict) -> OrderedMapping[str, Verdict]:
    return FrozenOrderedDict.of_pairs(
        (check, verdict) for check in LIBRARY_CHECKS
    )


def library_verdicts(
    layered: Layers | Verdict,
) -> OrderedMapping[str, Verdict]:
    match layered:
        case Verdict():
            return every(layered)
        case _:
            if layered.problem is not None:
                return FrozenOrderedDict.of({
                    "core": Verdict(
                        status=Failed(reason=Reason(text=layered.problem))
                    ),
                    "api": UNDESCRIBED,
                })
            if not layered.libraries:
                return every(NO_LIBRARIES)
            return FrozenOrderedDict()


def unstarted(log: str) -> Verdict:
    *_, error = ("", *log.splitlines())
    return Verdict(status=Failed(reason=Reason(text=error) if error else None))


def nextest_verdict(
    findings: Iterable[Finding],
    *,
    stale: Verdict,
    stability: NextestStability,
) -> Verdict:
    match stale.status:
        case Passed():
            return Verdict(
                status=Flaky()
                if stability is NextestStability.FLAKY
                else Passed(),
                findings=FrozenList.of(findings),
            )
        case Failed() | Flaky() | Skipped():
            return amend(
                stale,
                to(
                    Verdict,
                    findings=FrozenList(*findings, *stale.findings),
                ),
            )
        case _:
            assert_never(stale.status)
