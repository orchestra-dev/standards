from typing import Final, assert_never
lazy from collections.abc import Iterable

from std.collections import FrozenList
from std.record import record


@record
class ItemName:
    segments: FrozenList[str]

    def dotted(self) -> str:
        return ".".join(self.segments)


@record
class Unnamed:
    pass


type FindingItem = ItemName | Unnamed

UNNAMED: Final = Unnamed()


def item_at(segments: Iterable[str]) -> FindingItem:
    names = FrozenList.of(segments)
    return ItemName(segments=names) if names else UNNAMED


def listed(item: FindingItem, *, names: Iterable[str]) -> bool:
    match item:
        case ItemName():
            return item.dotted() in names
        case Unnamed():
            return False
        case _:
            assert_never(item)
