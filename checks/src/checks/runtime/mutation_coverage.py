lazy from collections.abc import Mapping

from librarian.core.edges import EdgeKind
from librarian.core.reaches import candidates
from librarian.core.units import Mutant, NamedTest, TestCase
from librarian.shell.application import Librarian
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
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


def current_recording(path: RepoPath, *, keys: Keys) -> Recording | None:
    librarian = keys.librarian
    if not isinstance(librarian, Librarian):
        return None
    recording = librarian.graph.recording(path)
    return (
        recording
        if recording is not None
        and keys.session.content(path) == recording.content
        else None
    )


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
    if isinstance(subject, TestCase) and any(
        edge.dst == symbol and edge.kind == EdgeKind.CALL
        for edge in keys.session.graph.uses.get(subject.test.id, ())
    ):
        return 0
    return (
        1 if recorded_hit(symbol, subject=subject, recording=recording) else 2
    )


def candidate_coverage(
    units: Mapping[str, Unit], *, keys: Keys, part: Part
) -> FrozenOrderedDict[str, FrozenList[TestPriority]]:
    symbols = FrozenOrderedDict(
        (name, unit.subject.symbol)
        for name, unit in units.items()
        if isinstance(unit.subject, Mutant)
    )
    covering = FrozenOrderedDict(
        (symbol, candidates(symbol, session=keys.session))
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
            selections(
                symbol,
                subjects=subjects,
                keys=keys,
                part=part,
                recordings=recordings,
            ),
        )
        for symbol, subjects in covering.items()
    )
    return FrozenOrderedDict(
        (name, selected[symbol]) for name, symbol in symbols.items()
    )


def in_part(path: RepoPath, *, part: Part) -> bool:
    return path.parts[: len(part.path.parts)] == part.path.parts


def selections(
    symbol: Symbol,
    *,
    subjects: FrozenList[NamedTest | TestCase],
    keys: Keys,
    part: Part,
    recordings: Mapping[RepoPath, Recording | None],
) -> FrozenList[TestPriority]:
    return FrozenList(
        (
            found,
            priority(
                subject,
                symbol=symbol.id,
                keys=keys,
                recording=recordings[path],
            ),
        )
        for subject in subjects
        if (path := test_path(subject)) in recordings
        and (found := test_id(subject, part=part)) is not None
    )
