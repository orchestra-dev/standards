from dataclasses import field
from enum import Enum, auto
from typing import Literal, final

from std.collections import FrozenList
from std.record import record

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
@record
class Source:
    text: str
    comments: FrozenList[Comment]
    attributes: FrozenList[Attribute] = field(default_factory=FrozenList)
    parse_status: ParseStatus = ParseStatus.PARTIAL
    syntax: object = field(default=None, compare=False, repr=False)
