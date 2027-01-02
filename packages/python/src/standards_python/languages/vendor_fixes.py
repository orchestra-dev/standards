from codecs import BOM_UTF8
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final, NotRequired, TypedDict, final
lazy from collections.abc import Iterator

import std.effect
from checks.base.values import Verdict
from checks.languages.scanning import Scan, rules_fixed, scan_report, unexcepted
from checks.runtime.decoder import decode_data
from std import result
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.consumers import grouped
from std.record import record
from std.result import Steps, do
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.plan.declaration import Context

from standards_python.languages.files import read_sources, write_changes
from standards_python.rules import rewrite_bindings
from standards_python.rules.vendor_literals import IMMUTABLE_LITERALS, positions


class Position(TypedDict, extra_items=JsonValue):
    line: int
    column: int


class Range(TypedDict, extra_items=JsonValue):
    start: Position


class ByteOffsets(TypedDict, closed=True):
    start: int
    end: int


class Replacement(TypedDict, extra_items=JsonValue):
    file: PurePosixPath
    ruleId: str
    range: Range
    replacementOffsets: NotRequired[ByteOffsets]
    replacement: NotRequired[str]


def position(edit: Replacement, *, prefix: bytes) -> tuple[int, int]:
    span = edit.get("range")
    start = span.get("start")
    line = start.get("line") + 1
    column = start.get("column")
    return line, column - 1 if prefix and line == 1 else column


def offsets(edit: Replacement) -> tuple[int, int]:
    match edit.get("replacementOffsets"):
        case None:
            return 0, 0
        case where:
            return where.get("start"), where.get("end")


@final
@record
class Patch:
    start: int
    end: int
    code: bytes
    needed: str


def annotation(
    original: bytes,
    *,
    changed: bytes,
    start: int,
) -> Iterator[Patch]:
    name, insertion, _ = changed.partition(b": Final")
    if not insertion or not name or not original.startswith(name):
        return
    yield Patch(
        start=start,
        end=start + len(name),
        code=name + insertion,
        needed=rewrite_bindings.TYPING,
    )


def proposed(
    source: bytes,
    *,
    edit: Replacement,
    needed: str,
) -> Iterator[Patch]:
    start, end = offsets(edit)
    replacement = edit.get("replacement")
    if replacement is None or start < 0 or end <= start or end > len(source):
        return
    changed = replacement.encode()
    original = source[start:end]
    if original == changed:
        return
    rule = edit.get("ruleId")
    if rule == rewrite_bindings.DECLARATIONS:
        yield from annotation(original, changed=changed, start=start)
        return
    if not changed.startswith(needed.encode()):
        return
    if rule == IMMUTABLE_LITERALS:
        yield from brackets(original, changed=changed, start=start)
        return
    constructor = rewrite_bindings.CONVERTS.get(rule)
    if constructor and original.startswith(constructor.encode()):
        yield renamed(changed, old=constructor, needed=needed, start=start)


def renamed(changed: bytes, *, old: str, needed: str, start: int) -> Patch:
    reader = f"{needed}.of".encode()
    return Patch(
        start=start,
        end=start + len(old),
        code=reader if changed.startswith(reader + b"(") else needed.encode(),
        needed=needed,
    )


def brackets(original: bytes, *, changed: bytes, start: int) -> Iterator[Patch]:
    inside = original[1:-1]
    end = start + len(original)
    if not inside.strip():
        yield Patch(
            start=start,
            end=end,
            code=changed,
            needed=rewrite_bindings.COLLECTION,
        )
        return
    body = inside if inside in changed else inside.strip()
    before, matched, after = changed.rpartition(body)
    if not matched or not before.startswith((
        b"FrozenList(",
        b"FrozenList.of(",
    )):
        return
    content = start + 1 + inside.index(body)
    yield Patch(
        start=start,
        end=content,
        code=before,
        needed=rewrite_bindings.COLLECTION,
    )
    yield Patch(
        start=content + len(body),
        end=end,
        code=after,
        needed=rewrite_bindings.COLLECTION,
    )


def start_of(patch: Patch) -> int:
    return patch.start


def chunks(
    patches: OrderedSequence[Patch],
    *,
    source: bytes,
) -> Iterator[bytes]:
    first = next(iter(patches))
    yield source[: first.start]
    yield first.code
    for left, right in pairwise(patches):
        yield source[left.end : right.start]
        yield right.code
    last = next(reversed(patches))
    yield source[last.end :]


def rewritten(
    source: bytes,
    *,
    edits: OrderedSequence[Replacement],
    path: PurePosixPath,
) -> bytes:
    body = source.removeprefix(BOM_UTF8)
    if (plan := rewrite_bindings.plan(body)) is None:
        return source
    prefix = source[: len(source) - len(body)]
    protected = positions(path, text=source.decode(encoding="utf-8-sig"))

    def patches(edit: Replacement) -> Iterator[Patch]:
        rule = edit.get("ruleId")
        site = position(edit, prefix=prefix)
        needed = plan.target(rule, site=site)
        if needed is None or (rule == IMMUTABLE_LITERALS and site in protected):
            return
        yield from proposed(source, edit=edit, needed=needed)

    changes = (change for edit in edits for change in patches(edit))
    ordered = FrozenList.of(sorted(changes, key=start_of))
    if not ordered or any(
        left.end > right.start for left, right in pairwise(ordered)
    ):
        return source
    used = FrozenOrderedSet.of(patch.needed for patch in ordered)
    text = b"".join(chunks(ordered, source=source))
    return prefix + plan.completed(text.removeprefix(BOM_UTF8), used=used)


def file_of(edit: Replacement) -> PurePosixPath:
    return edit.get("file")


@do
def changes(
    report: str,
    *,
    texts: OrderedMapping[PurePosixPath, bytes],
    allowed: OrderedMapping[str, FrozenOrderedSet[PurePosixPath]],
) -> Steps[FrozenOrderedDict[PurePosixPath, bytes], Malformed]:
    decoded = yield from result.collected(
        decode_data(line, Replacement) for line in report.splitlines() if line
    )
    kept = (
        edit
        for edit in decoded
        if file_of(edit) in allowed.get(edit.get("ruleId"), ())
    ) ^ grouped(by=file_of)
    return FrozenOrderedDict.of_pairs(
        (path, rewritten(text, edits=edits, path=path))
        for path, text in texts.items()
        if (edits := kept.get(path))
    )


BINDING_RULES: Final = "|".join(rewrite_bindings.REQUIRES)


@std.effect.do
def fixes_with_imports(
    context: Context,
    *,
    scan: Scan,
    exceptions: Exceptions,
) -> std.effect.Steps[None, Verdict | Malformed]:
    allowed = FrozenOrderedDict.of_pairs(
        (
            rule,
            FrozenOrderedSet.of(
                unexcepted(rule, files=scan.files, exceptions=exceptions)
            ),
        )
        for rule in rewrite_bindings.REQUIRES
    )
    report = yield from scan_report(
        context,
        report_suffix="python-fix",
        scan=scan,
        selected=("--filter", f"^(?:{BINDING_RULES})$"),
    )
    if not report:
        return None
    texts = yield from read_sources(context.project, files=scan.files)
    changed = yield from changes(report, texts=texts, allowed=allowed)
    _ = yield from write_changes(
        context.project, originals=texts, changes=changed
    )
    return None


@std.effect.do
def fixed(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
    exceptions: Exceptions,
) -> std.effect.Steps[Verdict, Verdict | Malformed]:
    general = next(iter(scans))
    if general.files:
        _ = yield from fixes_with_imports(
            context, scan=general, exceptions=exceptions
        )
    excluded = FrozenOrderedDict.of_pairs(
        (rule, general.files) for rule in rewrite_bindings.REQUIRES
    )
    verdict = yield from rules_fixed(
        context,
        scans=scans,
        exceptions=exceptions,
        excluded=excluded,
    )
    return verdict
