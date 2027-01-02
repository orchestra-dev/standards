from functools import cache
from pathlib import PurePosixPath
from typing import Final, assert_never, final, override
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result

ANY_DEPTH: Final = "**"
SEPARATOR: Final = "/"
RELATIVE: Final = FrozenOrderedSet("", ".", "..")


@final
@record
class AnyDepth: ...


@final
@record
class Segment:
    pattern: str


type GlobPart = AnyDepth | Segment


def written(part: GlobPart) -> str:
    match part:
        case AnyDepth():
            return ANY_DEPTH
        case Segment(pattern=pattern):
            return pattern
        case _:
            assert_never(part)


@final
@record
class Glob:
    parts: FrozenList[GlobPart]

    @classmethod
    def from_text(cls, text: str, /) -> Result[Glob, InvalidGlob]:
        match parse_glob(text):
            case InvalidGlob() as invalid:
                return Err(invalid)
            case glob:
                return Ok(glob)

    def to_text(self) -> str:
        return str(self)

    def matches(self, path: PurePosixPath) -> bool:
        return matched(path, glob=self)

    @override
    def __str__(self) -> str:
        return SEPARATOR.join(map(written, self.parts))


@cache
def matched(path: PurePosixPath, *, glob: Glob) -> bool:
    return path.full_match(str(glob))


@final
@record
class InvalidGlob:
    text: str
    reason: str


def glob_part(segment: str) -> GlobPart:
    return AnyDepth() if segment == ANY_DEPTH else Segment(pattern=segment)


def refusal(text: str) -> str | None:
    if not text:
        return "is empty"
    if text.startswith(SEPARATOR):
        return "is absolute"
    if "\\" in text:
        return "holds a backslash"
    if any(segment in RELATIVE for segment in text.split(SEPARATOR)):
        return "has an empty, `.` or `..` segment"
    return None


def parse_glob(text: str) -> Glob | InvalidGlob:
    match refusal(text):
        case None:
            return declared_glob(text)
        case reason:
            return InvalidGlob(text=text, reason=reason)


def declared_glob(text: str) -> Glob:
    return Glob(
        parts=FrozenList.of(glob_part(part) for part in text.split(SEPARATOR))
    )


def declared_globs(patterns: Iterable[str]) -> FrozenList[Glob]:
    return FrozenList.of(map(declared_glob, patterns))
