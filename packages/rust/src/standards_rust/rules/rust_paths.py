from typing import Final, final, override

from std.collections import FrozenList
from std.record import record

SEPARATOR: Final = "::"


@final
@record
class RustPath:
    segments: FrozenList[str]

    @override
    def __str__(self) -> str:
        return SEPARATOR.join(self.segments)


def rust_path(text: str) -> RustPath:
    return RustPath(segments=FrozenList.of(text.split(SEPARATOR)))
