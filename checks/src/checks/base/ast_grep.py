from dataclasses import field, replace
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    tally,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from std.collections import OrderedCollection

from checks.base import values
from checks.base.items import UNNAMED, FindingItem, item_at
from checks.base.schema import Records, Schema, Wanted, decoded
from checks.base.stale import Finding, reported, stale_exceptions
from checks.base.values import Outcome, posix
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.sides import Language


@final
@record
class Position:
    line: int
    column: int


@final
@record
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


AST_GREP_RECORD: Final[Schema[Match]] = Schema(name="AstGrepRecord")
ITEM_RECORD: Final[Schema[Item]] = Schema(name="ItemRecord")
ITEM: Final = "item"
WITHOUT_ITEMS: Final = FrozenList((f"--off={ITEM}",))
ONLY_ITEMS: Final = FrozenList(("--filter", f"^{ITEM}$"))
CONFIGS: Final = FrozenOrderedSet(("sgconfig.yml", "sgconfig.yaml"))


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
    configs: FrozenOrderedDict[str, str]
    reads: FrozenOrderedDict[str, FrozenList[str]]


def case_of(rule: PurePosixPath) -> str:
    return (rule.parent.parent / "tests" / f"{rule.stem}-test.yml").as_posix()


def is_rule(path: PurePosixPath, *, folder: PurePosixPath) -> bool:
    return (
        path.suffix == ".yml"
        and path.parent.name == "rules"
        and path.parent.parent == folder
    )


def rules(paths: Iterable[str]) -> Rules:
    file_paths = FrozenList(paths)
    pure = FrozenList(map(PurePosixPath, file_paths))
    folders = FrozenOrderedDict(
        (path.parent, path.as_posix()) for path in pure if path.name in CONFIGS
    )
    found = FrozenList(
        (path, folder, config)
        for folder, config in folders.items()
        for path in pure
        if is_rule(path, folder=folder)
    )
    named = FrozenOrderedSet(
        text
        for rule, _, _ in found
        for text in (rule.as_posix(), case_of(rule))
    )
    shared = FrozenList(
        (
            folder,
            FrozenList(
                path.as_posix()
                for path in pure
                if path.as_posix() not in named and path.is_relative_to(folder)
            ),
        )
        for folder in folders
    )
    present = FrozenOrderedSet(file_paths)
    return Rules(
        configs=FrozenOrderedDict(
            (rule.as_posix(), config) for rule, _, config in found
        ),
        reads=FrozenOrderedDict(
            (
                rule.as_posix(),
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


def named_files[P: (str, PurePosixPath)](
    files: Iterable[P],
    *,
    exceptions: Exceptions,
) -> Iterator[P]:
    return (
        path
        for path in files
        if any(
            entry.names and entry.path.matches(PurePosixPath(path))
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
        str(match.path),
        start=Position(line=match.line, column=match.column),
        items=items,
    )


def item_at_position(
    path: str, *, start: Position, items: Iterable[Item]
) -> FindingItem:
    def by_start(item: Item) -> tuple[int, int]:
        return ordered(item.span.start)

    located = PurePosixPath(path)
    return item_at(
        FrozenList(
            item.name
            for item in sorted(items, key=by_start)
            if item.path == located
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


def named(
    report: str,
    *,
    items: str,
    records: Records,
) -> Result[FrozenList[Match], Malformed]:
    listed = items_of(items, records=records)
    if isinstance(listed, Err):
        return Err(listed.error)
    return located(report, items=listed.value, records=records)


def located(
    report: str,
    *,
    items: Iterable[Item],
    records: Records,
) -> Result[FrozenList[Match], Malformed]:
    matched = parsed(report, records=records)
    if isinstance(matched, Err):
        return matched
    return Ok(
        FrozenList(
            replace(match, item=item_name(match, items=items))
            for match in at_threshold(matched.value)
        ),
    )


def run(
    scanned: Scanned,
    *,
    exceptions: Exceptions,
    records: Records,
) -> Result[Outcome, Malformed]:
    matched = named(scanned.report, items=scanned.items, records=records)
    if isinstance(matched, Err):
        return Err(matched.error)
    return Ok(judged(matched.value, scanned=scanned, exceptions=exceptions))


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
