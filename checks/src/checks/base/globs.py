from functools import cache
from pathlib import PurePosixPath
from typing import Final, assert_never, final, override
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record

ANY_DEPTH: Final = "**"
SEPARATOR: Final = "/"
RELATIVE: Final = FrozenOrderedSet(("", ".", ".."))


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
            return Glob(parts=FrozenList(map(glob_part, text.split(SEPARATOR))))
        case reason:
            return InvalidGlob(text=text, reason=reason)


def declared_glob(text: str) -> Glob:
    parsed = parse_glob(text)
    if isinstance(parsed, Glob):
        return parsed
    message = f"glob {text!r} {parsed.reason}"
    raise ValueError(message)


def declared_globs(patterns: Iterable[str]) -> FrozenList[Glob]:
    return FrozenList(map(declared_glob, patterns))
