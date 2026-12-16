from typing import Final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenOrderedSet
lazy from std.collections import OrderedMapping

from checks.base.exceptions import RECORD_FORMAT, Issue

TRIMS: Final = FrozenOrderedSet((
    "strip",
    "rstrip",
    "trim",
    "trim_end",
    "trimEnd",
))
JOINS: Final = FrozenOrderedSet[str](("join",))
SPLITS: Final = FrozenOrderedSet[str]((
    "split",
    "splitn",
    "rsplit",
    "split_once",
    "rsplit_once",
))
DELIMITERS: Final = FrozenOrderedSet((",", "|", ";", ":", "=", "\t", r"\t"))


def record_format_issues[L: Iterable[int]](
    lines: OrderedMapping[str, L],
) -> Iterator[Issue]:
    for file, found in lines.items():
        yield from (
            Issue(
                location=f"{file}:{line}",
                message=(
                    "[record-format] handwritten delimited file record;"
                    " fix: use a codec with a declared record type"
                ),
                rule=RECORD_FORMAT,
            )
            for line in sorted(FrozenOrderedSet(found))
        )
