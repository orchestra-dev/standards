import re
from ast import (
    Name,
    Store,
    parse,
    walk,
)
from pathlib import Path, PurePosixPath
from pkgutil import get_data
from re import IGNORECASE
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import unused_by_name
from checks.base.imports import source
from checks.base.values import Outcome, normalized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.record import amend, field, record, to
from std.result import Ok, catching
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.sides import Side
lazy from std.collections import OrderedMapping

from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.definitions import exported, private, special
from standards_python.rules.dependencies import entry_loaded
from standards_python.rules.keyed import KeyedField, keyed
from standards_python.rules.reached import unreached
from standards_python.rules.vulture import (
    SweepPairing,
    Swept,
    swept_outcome,
    vulture_texts,
)
from vulture import Vulture
lazy from standards_python.rules.outside_users import UsedBy
lazy from standards_python.rules.pyproject import Pyproject

CONFIDENCE: Final = 60
PACKAGE: Final = "__init__.py"
NOQA: Final = re.compile(r"# noqa", IGNORECASE)
TESTS_ONLY: Final = (
    ". Used only by tests. Fix: connect it to the production code that needs"
    " it or remove it and its tests."
)
OUT_OF_REACH: Final = (
    ". Nothing that runs reaches it. Fix: remove it together with the unused"
    " code that names it."
)

ADVICE: Final = (
    "No other repository uses these public names. They don't fail the check:"
)


@record
class Unused:
    path: PurePosixPath
    line: int
    name: str
    message: str
    confidence: int


def offered_names(
    declared: Pyproject,
    *,
    paths: Iterable[PurePosixPath],
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[tuple[PurePosixPath, str]]:
    interfaces = declared.tools.interfaces
    return (
        (path, name)
        for path in paths
        if source(path).module in interfaces
        and (text := sources.get(path)) is not None
        for name in exported(parse(text).body)
    )


def loaded_names(
    declared: Pyproject,
    *,
    paths: OrderedSequence[PurePosixPath],
    sources: OrderedMapping[PurePosixPath, str],
    used_by: UsedBy | None = None,
) -> FrozenList[tuple[PurePosixPath, str]]:
    outside = used_by.names() if used_by is not None else None

    def claimed(name: str) -> bool:
        return outside is None or name in outside or special(name)

    return FrozenList(
        *entry_loaded(declared, paths=paths),
        *(
            (path, name)
            for path, name in offered_names(
                declared, paths=paths, sources=sources
            )
            if claimed(name)
        ),
    )


def neutral_path(index: int, *, path: PurePosixPath) -> Path:
    module = PACKAGE if path.name == PACKAGE else "module.py"
    return Path("/") / str(index) / module


def stores_private(node: Name) -> bool:
    return isinstance(node.ctx, Store) and private(node.id)


@record
class Started:
    loaded: FrozenList[tuple[PurePosixPath, str]] = field(
        default_factory=FrozenList
    )
    spared: FrozenList[tuple[PurePosixPath, str]] = field(
        default_factory=FrozenList
    )


def private_variables(path: PurePosixPath, *, text: str) -> Iterator[Unused]:
    return (
        Unused(
            path=path,
            line=node.lineno,
            name=node.id,
            message=f"unused variable '{node.id}'",
            confidence=CONFIDENCE,
        )
        for node in walk(parse(text))
        if isinstance(node, Name) and stores_private(node)
    )


def kept(
    item: Unused,
    *,
    reported: OrderedSet[PurePosixPath],
    entered: OrderedSet[tuple[PurePosixPath, str]],
    fields: OrderedSet[KeyedField],
) -> bool:
    return (
        item.path in reported
        and (item.path, item.name) not in entered
        and KeyedField(path=item.path, line=item.line, name=item.name)
        not in fields
    )


def report(item: Unused) -> str:
    return f"{item.path}:{item.line}: {item.message} ({item.confidence}% confidence)"


@catching(OSError)
def vulture_data(path: Path) -> bytes | None:
    return get_data("vulture", path.as_posix())


def whitelist(path: Path) -> bytes | None:
    match vulture_data(path):
        case Ok(data):
            return data
        case _:
            return None


def whitelisted(scan: Vulture) -> None:
    for name in FrozenOrderedSet.of(item.name for item in scan.defined_imports):
        path = Path("whitelists") / f"{name}_whitelist.py"
        if data := whitelist(path):
            scan.scan(data.decode("utf-8"), filename=path)


def unsuppressed(text: str) -> str:
    return NOQA.sub("#-noqa", text)


@catching(RecursionError)
def scanned(sources: OrderedMapping[PurePosixPath, str]) -> Vulture:
    scan = Vulture()
    for index, (path, text) in enumerate(sources.items()):
        scan.scan(
            unsuppressed(text),
            filename=neutral_path(index, path=path),
        )
    return scan


def scanned_all(sources: OrderedMapping[PurePosixPath, str]) -> Vulture | None:
    match scanned(sources):
        case Ok(scan):
            whitelisted(scan)
            return None if scan.exit_code else scan
        case _:
            return None


def unused_code(
    scan: Vulture,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> FrozenList[Unused]:
    def location(item: Unused) -> tuple[str, int]:
        return item.path.as_posix().lower(), item.line

    paths = FrozenOrderedDict.of_pairs(
        (neutral_path(index, path=path), path)
        for index, path in enumerate(sources)
    )
    scanned = FrozenList.of(
        Unused(
            path=path,
            line=item.first_lineno,
            name=item.name,
            message=item.message,
            confidence=item.confidence,
        )
        for item in scan.get_unused_code()
        if (path := paths.get(item.filename)) is not None
    )
    hidden = FrozenList.of(
        variable
        for path, text in sources.items()
        for variable in private_variables(path, text=text)
        if variable.name not in scan.used_names
    )
    unique = FrozenOrderedSet(*scanned, *hidden)
    return FrozenList.of(
        sorted(
            unique,
            key=location,
        ),
    )


def sided(
    paths: Iterable[PurePosixPath],
    *,
    side: Side,
) -> Iterator[PurePosixPath]:
    return (file for file in paths if PYTHON_CODE.side(file) == side)


def normalized_path(path: PurePosixPath) -> PurePosixPath:
    name = normalized(path.as_posix())
    return PurePosixPath(name)


def read_from(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    paths: Iterable[PurePosixPath],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict.of_pairs(
        (normalized_path(path), text)
        for path in paths
        if (text := sources.get(path)) is not None
    )


def spared_names(
    exceptions: Exceptions,
    *,
    paths: OrderedSequence[PurePosixPath],
) -> FrozenList[tuple[PurePosixPath, str]]:
    return FrozenList.of(
        (path, segment)
        for entry in unused_by_name(exceptions.entries)
        for path in paths
        if entry.path.matches(path)
        for name in entry.names
        for segment in name.split(".")
    )


def dead_groups(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    reported: OrderedSet[PurePosixPath],
    entered: Iterable[tuple[PurePosixPath, str]],
    known: Iterable[Unused],
) -> FrozenList[Unused]:
    named = FrozenOrderedSet.of((item.path, item.name) for item in known)
    return FrozenList.of(
        Unused(
            path=item.path,
            line=item.line,
            name=item.name,
            message=f"unused {item.kind} '{item.name}'",
            confidence=CONFIDENCE,
        )
        for item in unreached(sources, own=reported, entered=entered)
        if (item.path, item.name) not in named
    )


def reason(item: Unused, *, tests: Vulture | None, grouped: bool) -> str:
    if tests is not None and item.name in tests.used_names:
        return TESTS_ONLY
    return OUT_OF_REACH if grouped else ""


def findings(
    side: Side,
    *,
    paths: OrderedSequence[PurePosixPath],
    sources: OrderedMapping[PurePosixPath, str],
    callers: Iterable[PurePosixPath] = (),
    started: Started | None = None,
) -> Iterator[str] | None:
    begun = started or Started()
    checked = FrozenList.of(sided(paths, side=side))
    scanned = read_from(sources, paths=(*checked, *callers))
    scan = scanned_all(scanned)
    if scan is None:
        return None
    reported = FrozenOrderedSet.of(map(normalized_path, checked))
    fields = keyed(scanned)
    entered = FrozenOrderedSet.of(
        (normalized_path(path), name) for path, name in begun.loaded
    )
    items = FrozenList.of(
        item
        for item in unused_code(scan, sources=scanned)
        if kept(item, reported=reported, entered=entered, fields=fields)
    )
    grouped = (
        dead_groups(
            scanned,
            reported=reported,
            entered=FrozenList(
                *entered,
                *((normalized_path(path), name) for path, name in begun.spared),
            ),
            known=items,
        )
        if side == "sources"
        else FrozenList[Unused]()
    )
    if side == "sources" and (items or grouped):
        test_sources = read_from(sources, paths=sided(paths, side="tests"))
        tests = scanned_all(test_sources)
    else:
        tests = None
    return (
        report(item) + reason(item, tests=tests, grouped=together)
        for found, together in ((items, False), (grouped, True))
        for item in found
    )


@record
class Reach:
    callers: FrozenList[PurePosixPath]
    tests: FrozenList[PurePosixPath] | None
    loaded: FrozenList[tuple[PurePosixPath, str]]


def swept(
    side: Side,
    *,
    paths: OrderedSequence[PurePosixPath],
    reach: Reach,
    sources: OrderedMapping[PurePosixPath, str],
    excepted: Exceptions,
) -> Outcome:
    found = findings(
        side,
        paths=paths,
        sources=sources,
        callers=reach.callers,
        started=Started(
            loaded=reach.loaded,
            spared=spared_names(excepted, paths=paths),
        ),
    )
    if found is None:
        return Outcome(status=1)
    other = (
        findings(
            "tests",
            paths=paths,
            sources=sources,
            callers=reach.tests,
            started=Started(loaded=reach.loaded),
        )
        if reach.tests is not None
        else None
    )
    report = "".join(f"{line}\n" for line in found)
    texts = vulture_texts(read_from(sources, paths=paths), exceptions=excepted)
    return swept_outcome(
        Swept(
            side=side,
            paths=FrozenList.of(paths),
            report=report,
            other=FrozenList.of(other) if other is not None else None,
        ),
        texts=texts,
        exceptions=excepted,
        pairing=SweepPairing.REQUIRED
        if reach.tests is not None
        else SweepPairing.INDEPENDENT,
    )


def advised(outcome: Outcome, *, strict: Outcome) -> Outcome:
    known = FrozenOrderedSet.of(outcome.lines)
    advice = FrozenList.of(
        line.removesuffix(TESTS_ONLY).removesuffix(OUT_OF_REACH)
        for line in strict.lines
        if line not in known
    )
    if not advice:
        return outcome
    return amend(
        outcome, to(Outcome, lines=FrozenList(*outcome.lines, ADVICE, *advice))
    )
