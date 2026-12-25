import re
from dataclasses import field, replace
from pathlib import PurePath, PurePosixPath
from typing import Final, Literal, final
lazy from collections.abc import Iterable, Iterator
lazy from re import Pattern

import std.result
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    tally,
)
from std.record import record
from std.result import Result, Steps, collected, do
from std.schema import Malformed
lazy from librarian.core.verification import LocalBinding
lazy from std.collections import OrderedCollection, OrderedSet

from checks.base import values
from checks.base.items import UNNAMED, FindingItem, item_at
from checks.base.schema import Records, Schema, Wanted, decoded
from checks.base.stale import Finding, reported, stale_exceptions
from checks.base.values import Outcome, posix
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.sides import Language


@final
@record(unknown="ignore")
class Position:
    line: int
    column: int


@final
@record(unknown="ignore")
class Span:
    start: Position
    end: Position


@final
@record
class Match:
    path: PurePosixPath
    line: int
    column: int
    rule: str
    message: str
    item: FindingItem
    min_file_count: int = 0
    macro: str | None = None


@final
@record
class Item:
    path: PurePosixPath
    span: Span
    name: str


@final
@record
class Scanned:
    report: str
    files: FrozenList[PurePosixPath]
    rules: FrozenOrderedSet[str] = field(default_factory=FrozenOrderedSet[str])
    items: str = ""
    local: LocalBinding | None = None


AST_GREP_RECORD: Final[Schema[Match]] = Schema(name="AstGrepRecord")
ITEM_RECORD: Final[Schema[Item]] = Schema(name="ItemRecord")
type RuleGrammar = Literal["python", "typescript", "tsx", "rust"]
ITEM: Final = "item"
WITHOUT_ITEMS: Final = FrozenList((f"--off={ITEM}",))
ONLY_ITEMS: Final = FrozenList(("--filter", f"^{ITEM}$"))
CONFIGS: Final = FrozenOrderedSet(("sgconfig.yml", "sgconfig.yaml"))
FILE_DETAILS: Final = re.compile(
    r"(.+): language=[A-Za-z][A-Za-z0-9]*,appliedRuleCount=[0-9]+"
)
RULE_DETAILS: Final = re.compile(
    r"(.+): finalSeverity=(?:Error|Warning|Info|Hint)"
)


@final
@record
class Grammar:
    language: Language
    suffixes: FrozenOrderedSet[str]


GRAMMARS: Final = FrozenOrderedDict.of({
    "python": Grammar(
        language="python",
        suffixes=FrozenOrderedSet((".py", ".pyi")),
    ),
    "rust": Grammar(language="rust", suffixes=FrozenOrderedSet((".rs",))),
    "typescript": Grammar(
        language="typescript",
        suffixes=FrozenOrderedSet((".ts", ".mts", ".cts", ".tsx")),
    ),
    "tsx": Grammar(language="typescript", suffixes=FrozenOrderedSet((".tsx",))),
    "javascript": Grammar(
        language="typescript",
        suffixes=FrozenOrderedSet((".js", ".mjs", ".cjs", ".jsx")),
    ),
})


@final
@record
class Rules:
    configs: FrozenOrderedDict[PurePosixPath, PurePosixPath]
    reads: FrozenOrderedDict[PurePosixPath, FrozenList[PurePosixPath]]


def inspected(
    lines: OrderedSequence[str],
    *,
    kind: str,
    details: Pattern[str],
    expected: OrderedSet[str],
    counts: str,
) -> bool:
    summary = f"sg: summary|{kind}: "
    totals = FrozenList(line for line in lines if line.startswith(summary))
    if totals != (summary + counts,):
        return False
    prefix = f"sg: entity|{kind}|"

    def entity(line: str) -> str:
        found = details.fullmatch(line.removeprefix(prefix))
        return found.group(1) if found is not None else ""

    seen = FrozenList(entity(line) for line in lines if line.startswith(prefix))
    return len(seen) == len(expected) and FrozenOrderedSet(seen) == expected


@final
@record
class Inventory:
    files: FrozenOrderedSet[PurePosixPath]
    empty: FrozenOrderedSet[PurePosixPath]
    shipped: FrozenOrderedSet[str]
    selected: FrozenList[str]

    def requested(self) -> FrozenOrderedSet[str]:
        if self.selected not in {ONLY_ITEMS, WITHOUT_ITEMS}:
            return FrozenOrderedSet()
        item = FrozenOrderedSet[str]((ITEM,))
        if self.selected == ONLY_ITEMS and ITEM not in self.shipped:
            return FrozenOrderedSet()
        return item if self.selected == ONLY_ITEMS else self.shipped - item

    def accounted(self, stderr: bytes) -> bool:
        lines = FrozenList(stderr.decode(errors="replace").splitlines())
        if any(line.startswith("ERROR:") for line in lines):
            return False
        rules = self.requested()
        skipped = len(self.shipped) - len(rules)
        visited = FrozenOrderedSet(map(str, self.files - self.empty))
        return (
            bool(rules)
            and inspected(
                lines,
                kind="file",
                details=FILE_DETAILS,
                expected=visited,
                counts=f"scannedFileCount={len(self.files)},skippedFileCount={len(self.empty)}",
            )
            and inspected(
                lines,
                kind="rule",
                details=RULE_DETAILS,
                expected=rules,
                counts=f"effectiveRuleCount={len(rules)},skippedRuleCount={skipped}",
            )
        )


def case_of[P: PurePath](rule: P) -> P:
    return rule.parent.parent / "tests" / f"{rule.stem}-test.yml"


def is_rule(path: PurePosixPath, *, folder: PurePosixPath) -> bool:
    return (
        path.suffix == ".yml"
        and path.parent.name == "rules"
        and path.parent.parent == folder
    )


def rules(paths: Iterable[PurePosixPath]) -> Rules:
    present = FrozenOrderedSet(paths)
    folders = FrozenOrderedDict(
        (path.parent, path) for path in present if path.name in CONFIGS
    )
    found = FrozenList(
        (path, folder, config)
        for folder, config in folders.items()
        for path in present
        if is_rule(path, folder=folder)
    )
    named = FrozenOrderedSet(
        path for rule, _, _ in found for path in (rule, case_of(rule))
    )
    shared = FrozenList(
        (
            folder,
            FrozenList(
                path
                for path in present
                if path not in named and path.is_relative_to(folder)
            ),
        )
        for folder in folders
    )
    return Rules(
        configs=FrozenOrderedDict((rule, config) for rule, _, config in found),
        reads=FrozenOrderedDict(
            (
                rule,
                FrozenList((
                    *(case for case in (case_of(rule),) if case in present),
                    *files,
                )),
            )
            for folder, files in shared
            for rule, home, _ in found
            if home == folder
        ),
    )


def fixed(message: str, *, note: str | None) -> str:
    return f"{message}; fix: {note}" if note else message


def parse_match(
    *,
    file: str,
    span: Span,
    rule: str,
    message: str,
    min_file_count: int,
) -> Match:
    start = one_based(span.start)
    return Match(
        path=PurePosixPath(posix(file)),
        line=start.line,
        column=start.column,
        rule=rule,
        message=message,
        item=UNNAMED,
        min_file_count=min_file_count,
    )


def named_files(
    files: Iterable[PurePosixPath],
    *,
    exceptions: Exceptions,
) -> Iterator[PurePosixPath]:
    return (
        path
        for path in files
        if any(
            entry.names and entry.path.matches(path)
            for entry in exceptions.entries
        )
    )


def one_based(position: Position) -> Position:
    return Position(line=position.line + 1, column=position.column)


def ordered(position: Position) -> tuple[int, int]:
    return (position.line, position.column)


def parse_item(*, file: str, span: Span, name: str) -> Item:
    return Item(
        path=PurePosixPath(posix(file)),
        span=Span(start=one_based(span.start), end=one_based(span.end)),
        name=name,
    )


def items_of(
    report: str,
    *,
    records: Records,
) -> Result[FrozenList[Item], Malformed]:
    return collected(
        FrozenList(
            decoded(
                records,
                schema=ITEM_RECORD,
                source=line,
                origin=f"item line {number}",
            )
            for number, line in numbered(report)
        ),
    )


def item_name(match: Match, *, items: Iterable[Item]) -> FindingItem:
    return item_at_position(
        match.path,
        start=Position(line=match.line, column=match.column),
        items=items,
    )


def item_at_position(
    path: PurePosixPath,
    *,
    start: Position,
    items: Iterable[Item],
) -> FindingItem:
    def by_start(item: Item) -> tuple[int, int]:
        return ordered(item.span.start)

    return item_at(
        FrozenList(
            item.name
            for item in sorted(items, key=by_start)
            if item.path == path
            and ordered(item.span.start)
            <= ordered(start)
            <= ordered(item.span.end)
        ),
    )


def numbered(report: str) -> Iterator[tuple[int, str]]:
    return (
        (number, line)
        for number, line in enumerate(report.splitlines(), 1)
        if line.strip()
    )


def wanted(report: str, *, items: str = "") -> FrozenList[Wanted]:
    return FrozenList((
        *(
            Wanted(schema=AST_GREP_RECORD, text=line)
            for _, line in numbered(report)
        ),
        *(Wanted(schema=ITEM_RECORD, text=line) for _, line in numbered(items)),
    ))


def parsed(
    report: str,
    *,
    records: Records,
) -> Result[FrozenList[Match], Malformed]:
    return collected(
        FrozenList(
            decoded(
                records,
                schema=AST_GREP_RECORD,
                source=line,
                origin=f"ast-grep line {number}",
            )
            for number, line in numbered(report)
        ),
    )


def at_threshold(found: OrderedCollection[Match]) -> FrozenList[Match]:
    def by_location(match: Match) -> tuple[str, tuple[int, int]]:
        return str(match.path), (match.line, match.column)

    in_file = tally((match.rule, match.path) for match in found)
    return FrozenList(
        sorted(
            (
                match
                for match in found
                if in_file.get((match.rule, match.path), 0)
                >= match.min_file_count
            ),
            key=by_location,
        ),
    )


@do
def named(
    report: str,
    *,
    items: str,
    records: Records,
) -> Steps[FrozenList[Match], Malformed]:
    listed = yield from items_of(items, records=records)
    matches = yield from located(report, items=listed, records=records)
    return matches


@do
def located(
    report: str,
    *,
    items: Iterable[Item],
    records: Records,
) -> Steps[FrozenList[Match], Malformed]:
    matches = yield from parsed(report, records=records)
    return FrozenList(
        replace(match, item=item_name(match, items=items))
        for match in at_threshold(matches)
    )


@std.result.do
def run(
    scanned: Scanned,
    *,
    exceptions: Exceptions,
    records: Records,
) -> std.result.Steps[Outcome, Malformed]:
    found = yield from named(
        scanned.report, items=scanned.items, records=records
    )
    return judged(found, scanned=scanned, exceptions=exceptions)


def judged(
    found: OrderedSequence[Match],
    *,
    scanned: Scanned,
    exceptions: Exceptions,
) -> Outcome:
    stale = stale_exceptions(
        FrozenList(
            entry
            for entry in exceptions.entries
            if entry.rule in scanned.rules
            and any(entry.path.matches(path) for path in scanned.files)
        ),
        found=FrozenList(
            Finding(path=match.path, rule=match.rule, item=match.item)
            for match in found
        ),
    )
    return reported(
        FrozenList(
            values.Finding(
                rule=match.rule,
                message=match.message,
                path=match.path,
                line=match.line,
            )
            for match in found
            if not exceptions.covers(
                match.rule,
                path=match.path,
                item=match.item,
            )
        ),
        stale=stale,
    )
