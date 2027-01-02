from typing import Literal, final
lazy from collections.abc import Callable, Iterable

from librarian.core.verification import ScopeName
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.consumers import tallied
from std.record import record, stateful
lazy from std.collections import OrderedMapping

lazy from checks.base.values import Finding

type Fate = Literal["killed", "survived", "uncovered"]


@final
@record
class Tally:
    killed: int = 0
    survived: int = 0
    uncovered: int = 0

    def text(self) -> str:
        return (
            f"{self.killed} killed, {self.survived} survived,"
            f" {self.uncovered} untested"
        )


def fate_tally(fates: Iterable[Fate]) -> Tally:
    counts = fates ^ tallied()
    return Tally(
        killed=counts.get("killed", 0),
        survived=counts.get("survived", 0),
        uncovered=counts.get("uncovered", 0),
    )


@final
@record
class Candidate:
    key: str
    scope: ScopeName
    replaced: str
    replacement: str


@final
@record
class KilledBy:
    test: str


type Observation = KilledBy | Finding
type ObserveMutations = Callable[[OrderedMapping[str, Observation]], None]


@final
@record
class RecordedCoverage:
    tests: FrozenOrderedDict[str, FrozenList[str]]
    collected: FrozenOrderedSet[str]
    profile: str | None = None


@final
@stateful
class MutationPlan:
    kept: FrozenOrderedDict[str, Literal["killed", "survived"]]
    coverage: FrozenOrderedDict[str, FrozenList[tuple[str, int]]]
    observe: ObserveMutations
    recorded: RecordedCoverage | None = None


type EffectiveCoverage = FrozenOrderedDict[str, FrozenList[str]]


@final
@record
class ImmediateKeying: ...


@final
@record
class DeferredKeying: ...


type MutationKeying = ImmediateKeying | DeferredKeying


@final
@record
class MutationSelection:
    candidates: FrozenList[Candidate]
    effective: EffectiveCoverage | None
    execution: str
    keying: MutationKeying = ImmediateKeying()


type PlanMutations = Callable[[MutationSelection], MutationPlan]
