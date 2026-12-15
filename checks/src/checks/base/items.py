from typing import Final, assert_never, final
lazy from collections.abc import Iterable

from std.collections import FrozenList
from std.record import record

lazy from checks.base.collections import Membership


@final
@record
class ItemName:
    segments: FrozenList[str]

    def dotted(self) -> str:
        return ".".join(self.segments)


@final
@record
class Unnamed:
    pass


type FindingItem = ItemName | Unnamed

UNNAMED: Final = Unnamed()


def item_at(segments: Iterable[str]) -> FindingItem:
    names = FrozenList(segments)
    return ItemName(segments=names) if names else UNNAMED


def listed(item: FindingItem, *, names: Membership[str]) -> bool:
    match item:
        case ItemName():
            return item.dotted() in names
        case Unnamed():
            return False
        case _:
            assert_never(item)
