from dataclasses import field, replace
from functools import reduce
from pathlib import Path, PurePosixPath
from typing import NotRequired, TypedDict, final
lazy from collections.abc import Iterator

from checks.base.values import Verdict
from checks.languages.judging import undecoded
from checks.languages.shared import Scan, rules_fixed, scan_report, unexcepted
from checks.runtime.decoder import decode_data
from std import result
from std.codec import json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
    grouped,
)
from std.effect import collected, effect
from std.files import write_bytes
from std.record import record
from std.result import Err, Ok, Result, Steps, do
from std.runtime import run
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.plan.declaration import Context

from standards_python.languages.files import read_regular
from standards_python.rules.vendor_literals import IMMUTABLE_LITERALS, positions


class Position(TypedDict, extra_items=json.Value):
    line: int
    column: int


class Range(TypedDict, extra_items=json.Value):
    start: Position


class ByteOffsets(TypedDict, closed=True):
    start: int
    end: int


class Replacement(TypedDict, extra_items=json.Value):
    file: PurePosixPath
    range: Range
    replacementOffsets: NotRequired[ByteOffsets]
    replacement: NotRequired[str]


@final
@record
class Rewritten:
    end: int = 0
    chunks: FrozenList[bytes] = field(default_factory=FrozenList)


def position(edit: Replacement) -> tuple[int, int]:
    span = edit.get("range")
    start = span.get("start")
    return start.get("line") + 1, start.get("column")


def offsets(edit: Replacement) -> tuple[int, int]:
    match edit.get("replacementOffsets"):
        case None:
            return 0, 0
        case where:
            return where.get("start"), where.get("end")


def rewritten(source: bytes, *, edits: OrderedSequence[Replacement]) -> bytes:
    def apply(current: Rewritten, edit: Replacement) -> Rewritten:
        start, end = offsets(edit)
        replacement = edit.get("replacement")
        if replacement is None or not current.end <= start < end <= len(source):
            return current
        return Rewritten(
            end=end,
            chunks=FrozenList((
                *current.chunks,
                source[current.end : start],
                replacement.encode(),
            )),
        )

    fixed = reduce(apply, sorted(edits, key=offsets), Rewritten())
    return b"".join((*fixed.chunks, source[fixed.end :]))


def file_of(edit: Replacement) -> PurePosixPath:
    return edit.get("file")


@do
def changes(
    report: str,
    *,
    texts: OrderedMapping[PurePosixPath, bytes],
    protected: OrderedMapping[PurePosixPath, OrderedSet[tuple[int, int]]],
) -> Steps[FrozenOrderedDict[PurePosixPath, bytes], Malformed]:
    decoded = yield from result.collected(
        decode_data(line, Replacement) for line in report.splitlines() if line
    )
    kept = grouped(
        (
            edit
            for edit in decoded
            if position(edit) not in protected.get(file_of(edit), ())
        ),
        by=file_of,
    )
    return FrozenOrderedDict(
        (path, rewritten(text, edits=edits))
        for path, text in texts.items()
        if (edits := kept.get(path))
    )


@effect
async def read_source(
    root: Path,
    path: PurePosixPath,
) -> Result[tuple[PurePosixPath, bytes | None], OSError]:
    match await read_regular(root / path):
        case Err(error):
            return Err(error)
        case result:
            return Ok((path, result.value))


def read_sources(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> Result[FrozenOrderedDict[PurePosixPath, bytes], Malformed]:
    match run(
        collected(read_source(context.project, path) for path in files),
        core_limit=1,
    ):
        case Err(error):
            return Err(Malformed(message=str(error)))
        case read:
            return Ok(
                FrozenOrderedDict(
                    (path, text)
                    for path, text in read.value
                    if text is not None
                )
            )


def kept_displays(
    texts: OrderedMapping[PurePosixPath, bytes],
) -> Iterator[tuple[PurePosixPath, OrderedSet[tuple[int, int]]]]:
    return (
        (path, protected)
        for path, text in texts.items()
        if (protected := positions(path, text=text.decode(errors="replace")))
    )


def fix_displays(
    context: Context,
    *,
    scan: Scan,
    protected: OrderedMapping[PurePosixPath, OrderedSet[tuple[int, int]]],
    texts: OrderedMapping[PurePosixPath, bytes],
) -> Verdict | None:
    if not protected:
        return None
    match scan_report(
        context,
        report_suffix="vendor-fix",
        scan=replace(scan, files=FrozenOrderedSet(protected)),
        selected=("--filter", f"^{IMMUTABLE_LITERALS}$"),
    ):
        case Err(error):
            return error
        case report:
            pass

    match changes(report.value, texts=texts, protected=protected):
        case Err(error):
            return undecoded(context, check="rules", error=error)
        case changed:
            pass
    match run(
        collected(
            write_bytes(context.project / path, patched, mode="replace")
            for path, patched in changed.value.items()
            if texts.get(path) != patched
        ),
        core_limit=1,
    ):
        case Err(error):
            return undecoded(
                context, check="rules", error=Malformed(message=str(error))
            )
        case _:
            return None


def fixed(
    context: Context, *, scans: OrderedSequence[Scan], exceptions: Exceptions
) -> Verdict:
    general = next(iter(scans))
    files = FrozenList(
        unexcepted(
            IMMUTABLE_LITERALS, files=general.files, exceptions=exceptions
        )
    )
    match read_sources(context, files=files):
        case Err(error):
            return undecoded(context, check="rules", error=error)
        case read:
            pass
    protected = FrozenOrderedDict(kept_displays(read.value))
    failure = fix_displays(
        context, scan=general, protected=protected, texts=read.value
    )
    if failure is not None:
        return failure
    return rules_fixed(
        context,
        scans=scans,
        exceptions=exceptions,
        excluded=FrozenOrderedDict((
            (IMMUTABLE_LITERALS, FrozenOrderedSet(protected)),
        )),
    )
