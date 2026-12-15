from dataclasses import field
from enum import StrEnum, auto
from itertools import chain
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.catalog import CORE
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from checks.base.catalog import Catalog, Entry
lazy from checks.base.collections import ReadableCollection, ReadableMapping
lazy from checks.base.values import Outcome

NO_FILES: Final[FrozenOrderedDict[PurePosixPath, str]] = FrozenOrderedDict()


def fixture_files(
    files: ReadableMapping[str, str],
) -> FrozenOrderedDict[PurePosixPath, str]:
    return FrozenOrderedDict(
        (PurePosixPath(path), text) for path, text in files.items()
    )


@final
@record
class Found:
    rule: str
    path: PurePosixPath | None = None
    line: int | None = None


@final
@record
class Ran:
    statuses: FrozenList[str]
    findings: FrozenList[Found] = field(default_factory=FrozenList)


@final
@record
class Recorded:
    output: str
    status: int = 0


NO_RECORDS: Final[FrozenOrderedDict[str, Recorded]] = FrozenOrderedDict()


@final
@record
class Case:
    rule: str
    check: str
    files: FrozenOrderedDict[PurePosixPath, str] = NO_FILES
    findings: FrozenList[Found] = field(default_factory=FrozenList)
    recorded: FrozenOrderedDict[str, Recorded] = NO_RECORDS
    record: str = ""
    removed: FrozenList[str] = field(default_factory=FrozenList)

    def sources(self) -> FrozenOrderedDict[str, str]:
        return FrozenOrderedDict(
            (str(path), text) for path, text in self.files.items()
        )

    @property
    def name(self) -> str:
        return f"{self.rule}-{'fails' if self.findings else 'passes'}"

    @property
    def expected(self) -> Ran:
        status = "failed" if self.findings else "passed"
        return Ran(statuses=FrozenList((status,)), findings=self.findings)


def own(catalog: Catalog) -> Iterator[Entry]:
    return (entry for entry in catalog.entries if entry not in CORE)


class CaseKind(StrEnum):
    FAILING = auto()
    PASSING = auto()


def covered(
    catalog: Catalog,
    *,
    entry: Entry,
    cases: Iterable[Case],
    kind: CaseKind,
) -> bool:
    return any(
        bool(case.findings) == (kind is CaseKind.FAILING)
        and catalog.entry(case.rule) == entry
        for case in cases
    )


def uncovered(
    catalog: Catalog,
    *,
    entries: Iterable[Entry],
    cases: ReadableCollection[Case],
) -> Iterator[str]:
    return (
        f"`{entry.kind}` has no {kind} case"
        for entry in entries
        for kind in CaseKind
        if not covered(catalog, entry=entry, cases=cases, kind=kind)
    )


def misnamed(cases: Iterable[Case]) -> Iterator[str]:
    return (
        f"`{case.name}` expects no finding of `{case.rule}`"
        for case in cases
        if case.findings
        and all(found.rule != case.rule for found in case.findings)
    )


def gaps(
    catalog: Catalog,
    *,
    entries: Iterable[Entry],
    cases: ReadableCollection[Case],
) -> Iterator[str]:
    return chain(
        uncovered(catalog, entries=entries, cases=cases), misnamed(cases)
    )


def within(folder: str, *, paths: Iterable[str]) -> Iterator[str]:
    prefix = "" if folder == "." else f"{folder}/"
    return (
        path.removeprefix(prefix) for path in paths if path.startswith(prefix)
    )


def reported(outcome: Outcome) -> Ran:
    return Ran(
        statuses=FrozenList(("failed" if outcome.status else "passed",)),
        findings=FrozenList(
            Found(rule=finding.rule, path=finding.path, line=finding.line)
            for finding in outcome.findings
        ),
    )
