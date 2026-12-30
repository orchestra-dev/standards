from typing import final, override

from std.collections import FrozenList
from std.record import error


@final
@error
class CheckTimeoutError(Exception):
    ended: FrozenList[int]

    @override
    def __str__(self) -> str:
        return f"timed out; ended {len(self.ended)} processes"
