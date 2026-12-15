from dataclasses import field
from enum import Enum, auto
from typing import Literal, final, override

from std.collections import FrozenList
from std.record import record, stateful

type Kind = Literal["line", "block", "doc", "docstring"]


@final
@record
class Comment:
    line: int
    kind: Kind
    text: str
    precedes: str = ""


@final
@record
class Attribute:
    line: int
    name: str
    arguments: str


class ParseStatus(Enum):
    PARTIAL = auto()
    COMPLETE = auto()


@final
@stateful
class Source:
    text: str
    comments: FrozenList[Comment]
    attributes: FrozenList[Attribute] = field(default_factory=FrozenList)
    parse_status: ParseStatus = ParseStatus.PARTIAL
    syntax: object = field(default=None, repr=False)

    def _values(self) -> FrozenList[object]:
        return FrozenList((
            self.text,
            self.comments,
            self.attributes,
            self.parse_status,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Source):
            return self._values() == other._values()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._values())
