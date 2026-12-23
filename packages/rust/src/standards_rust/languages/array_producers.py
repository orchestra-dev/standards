from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Never
lazy from collections.abc import Iterator

from checks.base.ast_grep import ByteRange, Match
from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
    tally,
)
from std.effect import Steps, do
from std.files import read
from std.result import Ok
from std.stream import each

from standards_rust.rules.resolved import ArrayProducerEvidence, Report

type Generator = tuple[PurePosixPath, ByteRange]


@do
def current_hashes(
    project: Path,
    *,
    reports: OrderedSequence[Report],
    texts: OrderedMapping[PurePosixPath, str],
) -> Steps[OrderedMapping[PurePosixPath, str], Never]:
    paths = FrozenOrderedSet(
        source.path
        for report in reports
        if (evidence := report.array_producers) is not None
        for source in evidence.sources
        if source.path.is_relative_to(project)
    )

    @do
    def confirmed(
        path: PurePosixPath,
    ) -> Steps[tuple[PurePosixPath, str] | None, Never]:
        name = path.relative_to(project)
        match texts.get(name):
            case None:
                return None
            case text:
                expected = text.encode()
        match (yield from ((project / name) >> read(bytes)).merged()):
            case bytes() as content if content == expected:
                return path, sha256(content).hexdigest()
            case _:
                return None

    entries = yield from (Ok(paths) >> each(confirmed, at_once=1))
    return FrozenOrderedDict(entry for entry in entries if entry is not None)


def complete(report: Report) -> ArrayProducerEvidence | None:
    evidence = report.array_producers
    if evidence is None:
        return None
    local = FrozenOrderedSet(evidence.files)
    paths = FrozenOrderedSet(source.path for source in evidence.sources)
    if (
        report.target.source in local
        and local <= FrozenOrderedSet(report.files)
        and len(paths) == len(evidence.sources)
        and paths <= local
    ):
        return evidence
    return None


def included(report: Report) -> OrderedSet[PurePosixPath]:
    evidence = complete(report)
    if evidence is None:
        return FrozenOrderedSet(report.files)
    return FrozenOrderedSet(evidence.files)


def unambiguous(spans: OrderedSequence[ByteRange]) -> Iterator[ByteRange]:
    for span, count in tally(spans).items():
        if count == 1 and 0 <= span.start < span.end:
            yield span


def votes(
    report: Report,
    *,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> Iterator[Generator]:
    evidence = complete(report)
    if evidence is None:
        return
    for source in evidence.sources:
        if source_hashes.get(source.path) != source.sha256:
            continue
        for span in unambiguous(source.closures):
            yield source.path, span


def proven(
    matches: OrderedSequence[Match],
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[Generator]:
    if any(report.target.source not in report.files for report in reports):
        return FrozenOrderedSet()
    candidates = tally(
        (project / row.path, row.byte_range)
        for row in matches
        if row.rule == "closure" and row.byte_range is not None
    )
    profiles = tally(path for report in reports for path in included(report))
    confirmed = tally(
        key
        for report in reports
        for key in votes(report, source_hashes=source_hashes)
    )
    return FrozenOrderedSet(
        (path, span)
        for (path, span), count in confirmed.items()
        if count == profiles.get(path) and candidates.get((path, span)) == 1
    )


def verified(
    row: Match,
    *,
    project: PurePosixPath,
    generators: OrderedSet[Generator],
) -> bool:
    return (
        row.rule == "closure"
        and row.byte_range is not None
        and (project / row.path, row.byte_range) in generators
    )
