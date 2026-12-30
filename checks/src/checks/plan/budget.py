from typing import final, override

from std.collections import FrozenList
from std.record import error


@final
@error
class OverBudgetError(Exception):
    ended: FrozenList[int]

    @override
    def __str__(self) -> str:
        return f"over budget; ended {len(self.ended)} processes"
