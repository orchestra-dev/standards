from collections import Counter
from typing import Literal, final
lazy from collections.abc import Sequence

from std.collections import FrozenOrderedDict
from std.record import record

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


def tallied(fates: Sequence[Fate]) -> Tally:
    counts = FrozenOrderedDict.of(Counter(fates))
    return Tally(
        killed=counts.get("killed", 0),
        survived=counts.get("survived", 0),
        uncovered=counts.get("uncovered", 0),
    )
