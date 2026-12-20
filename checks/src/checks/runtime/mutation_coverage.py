from pathlib import PurePosixPath
from typing import assert_never
lazy from collections.abc import Iterable, Iterator

from librarian.core.declared_reads import Reach
from librarian.core.edges import EdgeKind, of_kinds
from librarian.core.reaches import candidates, keying
from librarian.core.units import Mutant, NamedTest, TestCase
from librarian.shell.application import Librarian
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from librarian.core.keys import Part
lazy from librarian.core.recordings import Recording
lazy from librarian.core.symbols import Symbol, SymbolId
lazy from librarian.core.tree import RepoPath
lazy from librarian.core.units import Unit
lazy from librarian.shell.interfaces.library import Keys

from checks.runtime.units import test_id

type TestPriority = tuple[str, int]


def test_path(subject: NamedTest | TestCase) -> RepoPath:
    match subject:
        case NamedTest(file=file):
            return file.path
        case TestCase(test=test):
            return test.id.path
        case _:
            assert_never(subject)


def current_recording(path: RepoPath, *, keys: Keys) -> Recording | None:
    match keys.application:
        case Librarian(graph=graph):
            recording = next(iter(graph.shared_of(path)), None)
            return (
                recording
                if recording is not None
                and keys.session.content(path) == recording.content
                else None
            )
        case _:
            return None


def recorded_hit(
    symbol: SymbolId,
    *,
    subject: NamedTest | TestCase,
    recording: Recording | None,
) -> bool:
    if recording is None:
        return False
    return symbol in recording.module.symbols or any(
        symbol in case.symbols
        and (isinstance(subject, NamedTest) or case.test == subject.test.id)
        for case in recording.cases
    )


def priority(
    subject: NamedTest | TestCase,
    *,
    symbol: SymbolId,
    keys: Keys,
    recording: Recording | None,
) -> int:
    match subject:
        case TestCase() if any(
            edge.dst == symbol
            for edge in of_kinds(
                FrozenList(keys.session.graph.uses.get(subject.test.id, ())),
                kinds=FrozenList((EdgeKind.CALL,)),
            )
        ):
            return 0
        case _:
            return (
                1
                if recorded_hit(symbol, subject=subject, recording=recording)
                else 2
            )


def candidate_coverage(
    units: OrderedMapping[str, Unit],
    *,
    keys: Keys,
    part: Part,
    effective: OrderedMapping[str, FrozenList[str]] | None = None,
) -> FrozenOrderedDict[str, FrozenList[TestPriority]]:
    symbols = FrozenOrderedDict(
        (name, unit.subject.symbol)
        for name, unit in units.items()
        if isinstance(unit.subject, Mutant)
    )
    indexed = keying(Reach(keys.session))
    covering = FrozenOrderedDict(
        (symbol, candidates(symbol, keying=indexed))
        for symbol in FrozenOrderedSet(symbols.values())
    )
    recordings = FrozenOrderedDict(
        (path, current_recording(path, keys=keys))
        for path in FrozenOrderedSet(
            test_path(subject)
            for subjects in covering.values()
            for subject in subjects
            if in_part(test_path(subject), part=part)
        )
    )
    selected = FrozenOrderedDict(
        (
            symbol,
            FrozenList(
                selections(
                    symbol,
                    subjects=subjects,
                    keys=keys,
                    part=part,
                    recordings=recordings,
                )
            ),
        )
        for symbol, subjects in covering.items()
    )
    priorities = FrozenOrderedDict(
        (name, selected.get(symbol, FrozenList()))
        for name, symbol in symbols.items()
    )
    return (
        FrozenOrderedDict(effective_ranking(effective, priorities=priorities))
        if effective is not None
        else priorities
    )


def test_rank(node: str, *, ranking: OrderedMapping[str, int]) -> int:
    path, delimiter, tail = node.partition("::")
    test, _, _ = tail.partition("[")
    return ranking.get(path + delimiter + test, ranking.get(path, 2))


def effective_ranking(
    effective: OrderedMapping[str, FrozenList[str]],
    *,
    priorities: OrderedMapping[str, FrozenList[TestPriority]],
) -> Iterator[tuple[str, FrozenList[TestPriority]]]:
    return (
        (
            name,
            FrozenList(
                ranked_tests(
                    nodes, ranking=FrozenOrderedDict(priorities.get(name, ()))
                )
            ),
        )
        for name, nodes in effective.items()
    )


def ranked_tests(
    nodes: Iterable[str],
    *,
    ranking: OrderedMapping[str, int],
) -> Iterator[TestPriority]:
    yield from ((node, test_rank(node, ranking=ranking)) for node in nodes)


def in_part(path: RepoPath, *, part: Part) -> bool:
    return PurePosixPath(str(path)).is_relative_to(str(part.path))


def selections(
    symbol: Symbol,
    *,
    subjects: Iterable[NamedTest | TestCase],
    keys: Keys,
    part: Part,
    recordings: OrderedMapping[RepoPath, Recording | None],
) -> Iterator[TestPriority]:
    yield from (
        (
            found,
            priority(
                subject,
                symbol=symbol.id,
                keys=keys,
                recording=recordings.get(path),
            ),
        )
        for subject in subjects
        if (path := test_path(subject)) in recordings
        and (found := test_id(subject, part=part)) is not None
    )
