from ast import (
    AST,
    AsyncFunctionDef,
    Attribute,
    ClassDef,
    FunctionDef,
    Name,
    Store,
    alias,
    arg,
    walk,
)
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, assert_never
lazy from collections.abc import Iterable, Iterator

import checks.base.stale
from checks.base import values
from checks.base.exceptions import (
    EXCEPTIONS,
    UNUSED,
    ExceptionEntry,
    Exceptions,
    RuleId,
    mixed_unused,
    unused_by_name,
)
from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module
from checks.base.items import FindingItem, ItemName, Unnamed, item_at, listed
from checks.base.stale import issue_line, stale_exceptions
from checks.base.values import Outcome, any_match, listing, posix, text
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, record, to
from std.result import Ok
lazy from checks.base.ast_grep import Item
lazy from checks.base.sides import Side

from standards_python.rules.catalog import PYTEST_MODULES, PYTHON_CODE
from standards_python.rules.items import first_line, python_items

GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(UNUSED): Guided(
        note=(
            "delete a function, class, variable or import that no code outside"
            " tests uses, together with the tests that only exercise it. If"
            " another repository uses a public name, record that with"
            " `python -m standards_python used-by CHECKOUT`"
        ),
        topic=Topic.MODULES,
    ),
})
FUNCTION_HOOKS: Final = FrozenOrderedSet(
    "setup_module", "teardown_module", "setup_function", "teardown_function"
)
HOOK_PREFIX: Final = "pytest_"
METHOD_HOOKS: Final = FrozenOrderedSet(
    "setup_class", "teardown_class", "setup_method", "teardown_method"
)


def qualified(
    found: OrderedSequence[Item],
    *,
    line: int,
    name: str,
) -> ItemName:
    def start_line(item: Item) -> int:
        return item.span.start.line

    enclosing = sorted(
        (
            item
            for item in found
            if item.span.start.line <= line <= item.span.end.line
            and not (item.name == name and line == item.span.start.line)
        ),
        key=start_line,
    )
    return ItemName(
        segments=FrozenList(*(item.name for item in enclosing), name),
    )


@record
class Finding:
    line: str
    file: PurePosixPath
    kind: str
    item: FindingItem
    number: int | None = None
    message: str = ""


def finding_of(
    line: str,
    *,
    texts: OrderedMapping[PurePosixPath, str],
) -> Finding:
    file, _, rest = line.partition(":")
    number, _, message = rest.partition(":")
    before, _, quoted = message.partition("'")
    name, _, _ = quoted.partition("'")
    words = before.split()
    kind = next(reversed(words), "")
    path = PurePosixPath(posix(file))
    text = texts.get(path)
    if not number.isdigit():
        return Finding(
            line=line,
            file=path,
            kind=kind,
            item=item_at((name,) if name else ()),
            message=message.strip(),
        )
    if text is None:
        return Finding(
            line=line,
            file=path,
            kind=kind,
            item=item_at((name,) if name else ()),
            number=int(number),
            message=message.strip(),
        )
    items = FrozenList.of(python_items(path, text=text))
    return Finding(
        line=line,
        file=path,
        kind=kind,
        item=qualified(
            items,
            line=int(number),
            name=name,
        ),
        number=int(number),
        message=message.strip(),
    )


def run_by_pytest(finding: Finding) -> bool:
    match finding.item:
        case ItemName(segments=segments):
            return pytest_hook(
                finding,
                segments=segments,
            ) or collected_by_pytest(finding, segments=segments)
        case Unnamed():
            return False
        case _:
            assert_never(finding.item)


def pytest_hook(finding: Finding, *, segments: OrderedSequence[str]) -> bool:
    match finding.kind, segments:
        case ("function", (name,)) | ("method", (_, name)):
            return name.startswith(HOOK_PREFIX)
        case _:
            return False


def collected_by_pytest(
    finding: Finding,
    *,
    segments: OrderedSequence[str],
) -> bool:
    *owners, name = segments
    in_classes = all(owner.startswith("Test") for owner in owners)
    match finding.kind:
        case "class":
            named = in_classes and name.startswith("Test")
        case "function":
            named = not owners and (
                name.startswith("test_") or name in FUNCTION_HOOKS
            )
        case "method":
            named = (
                bool(owners)
                and in_classes
                and (name.startswith("test_") or name in METHOD_HOOKS)
            )
        case _:
            named = False
    return named and any_match(finding.file, globs=PYTEST_MODULES)


def drops(entry: ExceptionEntry, *, finding: Finding) -> bool:
    return entry.covers(UNUSED, path=finding.file, item=finding.item)


def bound(node: AST) -> FrozenList[tuple[int, str]]:
    match node:
        case ClassDef() | FunctionDef() | AsyncFunctionDef():
            return FrozenList((first_line(node), node.name))
        case Name(ctx=Store()):
            return FrozenList((node.lineno, node.id))
        case Attribute(ctx=Store()):
            return FrozenList((node.lineno, node.attr))
        case alias():
            name, _, _ = (node.asname or node.name).partition(".")
            return FrozenList((node.lineno, name))
        case arg():
            return FrozenList((node.lineno, node.arg))
        case _:
            return FrozenList()


def items(path: PurePosixPath, *, text: str) -> Iterator[ItemName]:
    match parsed_module(text):
        case Ok(tree):
            pass
        case _:
            return iter(())
    found = FrozenList.of(python_items(path, text=text))
    return (
        qualified(found, line=line, name=name)
        for node in walk(tree)
        for line, name in bound(node)
    )


@record
class Swept:
    side: Side
    paths: FrozenList[PurePosixPath]
    report: str
    other: FrozenList[str] | None = None


def stale(
    entry: ExceptionEntry,
    *,
    findings: OrderedSequence[Finding],
    swept: Swept,
    texts: OrderedMapping[PurePosixPath, str],
) -> Iterator[str]:
    covered = FrozenList.of(
        file for file in swept.paths if entry.path.matches(file)
    )
    here = FrozenList.of(
        path for path in covered if PYTHON_CODE.side(path) == swept.side
    )
    if not here:
        return iter(())
    defined_here = FrozenOrderedSet.of(
        item.dotted()
        for path in here
        for item in items(path, text=text(texts, path=path))
    )
    defined = FrozenOrderedSet.of(
        item.dotted()
        for path in covered
        for item in items(path, text=text(texts, path=path))
    )
    return (
        (
            f"{EXCEPTIONS} ({entry.path}): unused name `{name}` matches no"
            " finding; fix: remove it from `names`"
        )
        for name in entry.names
        if (name in defined_here or name not in defined)
        and not any(
            listed(finding.item, names=(name,))
            and entry.path.matches(finding.file)
            for finding in findings
        )
    )


def vulture_findings(
    lines: Iterable[str],
    *,
    texts: OrderedMapping[PurePosixPath, str],
) -> Iterator[Finding]:
    return (
        finding
        for line in lines
        if not run_by_pytest(finding := finding_of(line, texts=texts))
    )


def broad_entry(
    entry: ExceptionEntry,
    *,
    checked: OrderedSequence[PurePosixPath],
) -> bool:
    return (
        entry.rule == UNUSED
        and entry.whole_path()
        and any(entry.path.matches(path) for path in checked)
    )


def filter_vulture(
    swept: Swept,
    *,
    texts: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
) -> Outcome:
    entries = exceptions.entries
    lines = swept.report.splitlines()
    findings = FrozenList.of(vulture_findings(lines, texts=texts))
    complete = (*findings, *vulture_findings(swept.other or (), texts=texts))
    kept = FrozenList.of(
        finding
        for finding in findings
        if not any(drops(entry, finding=finding) for entry in entries)
    )
    checked = FrozenList.of(
        path for path in swept.paths if PYTHON_CODE.side(path) == swept.side
    )
    unchecked = FrozenList.of(
        path
        for path in swept.paths
        if PYTHON_CODE.side(path) != swept.side and swept.other is None
    )
    broad = FrozenList.of(
        entry for entry in entries if broad_entry(entry, checked=checked)
    )
    stale_broad = stale_exceptions(
        broad,
        found=FrozenList.of(
            checks.base.stale.Finding(
                path=finding.file,
                rule=UNUSED,
                item=finding.item,
            )
            for finding in complete
        ),
        unchecked=unchecked,
    )
    unmatched = FrozenList(
        *map(issue_line, stale_broad),
        *(
            line
            for entry in unused_by_name(entries)
            for line in stale(
                entry,
                findings=findings,
                swept=swept,
                texts=texts,
            )
        ),
    )
    return amend(
        listing(FrozenList.of(finding.line for finding in kept) + unmatched),
        to(
            Outcome,
            findings=FrozenList(
                *(
                    values.Finding(
                        rule=UNUSED,
                        message=finding.message,
                        path=finding.file,
                        line=finding.number,
                    )
                    for finding in kept
                ),
                *(
                    values.Finding(
                        rule=UNUSED,
                        message=line,
                        path=EXCEPTIONS,
                    )
                    for line in unmatched
                ),
            ),
        ),
    )


def pairs_tests(
    side: Side,
    *,
    entries: OrderedSequence[ExceptionEntry],
    paths: Iterable[PurePosixPath],
) -> bool:
    return side == "sources" and mixed_unused(
        entries,
        sided=FrozenList.of(
            (path, found) for path in paths if (found := PYTHON_CODE.side(path))
        ),
    )


class SweepPairing(Enum):
    INDEPENDENT = auto()
    REQUIRED = auto()


def swept_outcome(
    swept: Swept,
    *,
    texts: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    pairing: SweepPairing,
) -> Outcome:
    outcome = filter_vulture(swept, texts=texts, exceptions=exceptions)
    failed = bool(outcome.lines) or (
        pairing is SweepPairing.REQUIRED and swept.other is None
    )
    return amend(outcome, to(Outcome, status=1 if failed else 0))


def holds_pytest_items(path: PurePosixPath, *, content: str) -> bool:
    return HOOK_PREFIX in content or any_match(path, globs=PYTEST_MODULES)


def vulture_texts(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    exceptions: Exceptions,
) -> OrderedMapping[PurePosixPath, str]:
    entries = FrozenList.of(unused_by_name(exceptions.entries))
    return FrozenOrderedDict.of_pairs(
        (path, content)
        for path, content in sources.items()
        if holds_pytest_items(path, content=content)
        or any(entry.path.matches(path) for entry in entries)
    )
