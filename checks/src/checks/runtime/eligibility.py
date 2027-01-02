from enum import Enum
from typing import assert_never, final

from librarian.core import verification
from librarian.core.declarations import AlwaysRuns
from librarian.core.hermetic import (
    MissingProfile,
    ProfileInputUnavailable,
    ProfileUnavailable,
    RequiresExecution,
)
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record


class Fresh(Enum):
    NO_PROFILE = "no execution profile"
    UNCONTROLLED = "uncontrolled inputs"
    UNENFORCED = "execution profile not enforceable here"
    UNRESOLVED = "inputs the index cannot resolve"
    DECLARED = "declared to always run"
    TEST_AUDIT = "pytest read audit"
    MUTATION_WITNESS = "mutation witness"
    FRESH_SCAN = "fresh scan"


@final
@record
class Eligibility:
    part: str
    reusable: int
    fresh: FrozenOrderedDict[Fresh, int]
    refused: int = 0

    @property
    def units(self) -> int:
        return self.reusable + sum(self.fresh.values())


def always(found: AlwaysRuns) -> Fresh:
    if found.limits:
        return Fresh.UNRESOLVED
    match found.execution:
        case MissingProfile():
            return Fresh.NO_PROFILE
        case RequiresExecution():
            return Fresh.UNCONTROLLED
        case ProfileInputUnavailable() | ProfileUnavailable():
            return Fresh.UNENFORCED
        case None:
            return Fresh.DECLARED


def reason(
    required: AlwaysRuns | verification.Requirement | None,
) -> Fresh | None:
    match required:
        case None:
            return None
        case AlwaysRuns():
            return always(required)
        case verification.Requirement.TEST_AUDIT:
            return Fresh.TEST_AUDIT
        case verification.Requirement.MUTATION_WITNESS:
            return Fresh.MUTATION_WITNESS
        case verification.Requirement.FRESH_SCAN:
            return Fresh.FRESH_SCAN
        case _:
            assert_never(required)


def eligibility(plan: verification.Plan) -> Eligibility:
    reasons = FrozenList.of(
        reason(item.required) for work in plan.checks.values() for item in work
    )
    return Eligibility(
        part=str(plan.part.path) or ".",
        reusable=0 if plan.refusals else reasons.count(None),
        fresh=FrozenOrderedDict.of_pairs(
            (each, count)
            for each in Fresh
            if (count := reasons.count(each)) > 0
        ),
        refused=len(plan.refusals),
    )


def summary(found: Eligibility) -> str:
    counted = f"{found.part}: {found.reusable} of {found.units} units reusable"
    fresh = ", ".join(
        f"{count} {each.value}"
        for each in Fresh
        if (count := found.fresh.get(each)) is not None
    )
    refused = (
        f"; the planner refused {found.refused} checks, so none can publish"
        if found.refused
        else ""
    )
    return counted + (f"; fresh execution: {fresh}" if fresh else "") + refused
