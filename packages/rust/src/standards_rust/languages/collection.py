from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple, Never
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
    grouped,
    tally,
)
from std.effect import Steps, do
from std.files import read
from std.result import Ok
from std.stream import each
lazy from checks.base.ast_grep import Match

from standards_rust.rules.resolved import Diagnostic, Report

RULE: Final = "construct-type-infer"
PROOF: Final = "collect-item-projection-proof"
SLOTS: Final = FrozenOrderedSet(("vec:0", "option:0", "result:0", "result:1"))


class Position(NamedTuple):
    path: PurePosixPath
    line: int
    column: int


def position(row: Match) -> Position:
    return Position(row.path, row.line, row.column)


class Source(NamedTuple):
    digest: str
    lines: FrozenList[str]


@do
def current_sources(
    project: Path,
    *,
    reports: OrderedSequence[Report],
    sources: OrderedMapping[PurePosixPath, str],
) -> Steps[OrderedMapping[PurePosixPath, str], Never]:
    paths = FrozenOrderedSet(
        row.site.path.relative_to(project)
        for report in reports
        for row in report.findings
        if row.rule == PROOF and row.site.path.is_relative_to(project)
    )

    @do
    def confirmed(
        path: PurePosixPath,
    ) -> Steps[tuple[PurePosixPath, str] | None, Never]:
        match sources.get(path):
            case None:
                return None
            case text:
                content = yield from ((project / path) >> read(bytes)).merged()
                if content == text.encode():
                    return path, text
                return None

    entries = yield from (Ok(paths) >> each(confirmed, at_once=1))
    return FrozenOrderedDict(entry for entry in entries if entry is not None)


def snapshot(text: str) -> Source:
    return Source(
        digest=sha256(text.encode()).hexdigest(),
        lines=FrozenList(text.split("\n")),
    )


def identified(message: str, *, source: Source) -> bool:
    slot, separator, hashes = message.partition(":sha256=")
    digest, joined, item = hashes.partition(":sha256=")
    return (
        bool(separator and joined)
        and slot in SLOTS
        and digest == source.digest
        and len(item) == len(source.digest)
        and all(char in "0123456789abcdef" for char in item)
    )


def exact(
    row: Diagnostic,
    /,
    *,
    source: Source,
    point: Position,
) -> bool:
    if not row.owner or not 1 <= point.line <= len(source.lines):
        return False
    (line,) = source.lines[point.line - 1 : point.line]
    if point.column < 0 or line[point.column : point.column + 1] != "_":
        return False
    byte = len(line[: point.column].encode())
    site = row.site
    if (
        site.end_line != site.line
        or site.end_column != site.column + 1
        or site.byte_column != byte
        or site.end_byte_column != byte + 1
    ):
        return False
    return identified(row.message, source=source)


def included(report: Report) -> FrozenOrderedSet[PurePosixPath]:
    return FrozenOrderedSet((*report.files, report.target.source))


def location(fact: Diagnostic) -> Position:
    site = fact.site
    return Position(site.path, site.line, site.column - 1)


def votes(report: Report) -> Iterator[Diagnostic]:
    paths = included(report)
    rows = grouped(
        (row for row in report.findings if row.rule == PROOF), by=location
    )
    return (
        fact
        for point, facts in rows.items()
        if point.path in paths and len(facts) == 1
        for fact in facts
    )


def covered(report: Report) -> FrozenOrderedSet[PurePosixPath]:
    observed = FrozenOrderedSet(
        row.site.path for row in report.findings if row.rule == PROOF
    )
    return included(report) | observed


def unanimous(
    reports: OrderedSequence[Report],
    *,
    project: PurePosixPath,
) -> OrderedMapping[Position, Diagnostic]:
    coverage = tally(path for report in reports for path in covered(report))
    confirmations = tally(fact for report in reports for fact in votes(report))
    return FrozenOrderedDict(
        (
            Position(
                site.path.relative_to(project), site.line, site.column - 1
            ),
            fact,
        )
        for fact, count in confirmations.items()
        if (site := fact.site).path.is_relative_to(project)
        and count == coverage.get(site.path)
    )


def proven(
    matches: Iterable[Match],
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    sources: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[Position]:
    counts = tally(position(row) for row in matches if row.rule == RULE)
    if not counts:
        return FrozenOrderedSet()
    confirmed = unanimous(reports, project=project)
    paths = FrozenOrderedSet(
        point.path for point in confirmed if counts.get(point) == 1
    )
    current = FrozenOrderedDict(
        (path, snapshot(text))
        for path in paths
        if (text := sources.get(path)) is not None
    )
    candidates = (
        (point, row)
        for point, row in confirmed.items()
        if counts.get(point) == 1
    )
    return FrozenOrderedSet(
        point
        for point, row in candidates
        if (source := current.get(point.path)) is not None
        and exact(row, source=source, point=point)
    )
