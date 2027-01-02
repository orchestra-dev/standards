lazy from collections.abc import Iterator

from librarian.core.codebase import CoverageEvidence
from librarian.core.units import Mutant
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
lazy from librarian.core.codebase import TestCoverage
lazy from librarian.core.keys import Part
lazy from librarian.core.units import Unit
lazy from librarian.shell.interfaces.library import Keys

from checks.runtime.units import test_id

type TestPriority = tuple[str, int]


def priority(coverage: TestCoverage) -> int:
    if CoverageEvidence.DIRECT_CALL in coverage.evidence:
        return 0
    return 1 if CoverageEvidence.RECORDED in coverage.evidence else 2


def candidate_coverage(
    units: OrderedMapping[str, Unit],
    *,
    keys: Keys,
    part: Part,
    effective: OrderedMapping[str, FrozenList[str]] | None = None,
) -> FrozenOrderedDict[str, FrozenList[TestPriority]]:
    symbols = FrozenOrderedDict.of_pairs(
        (name, unit.subject.symbol)
        for name, unit in units.items()
        if isinstance(unit.subject, Mutant)
    )
    covering = keys.analysis.test_coverage(symbols.values(), part=part)
    selected = FrozenOrderedDict.of_pairs(
        (
            symbol,
            FrozenList.of(
                (node, priority(hit))
                for hit in hits
                if (node := test_id(hit.subject, part=part)) is not None
            ),
        )
        for symbol, hits in covering.items()
    )
    priorities = FrozenOrderedDict.of_pairs(
        (name, selected.get(symbol, FrozenList()))
        for name, symbol in symbols.items()
    )
    return (
        FrozenOrderedDict.of_pairs(
            effective_ranking(effective, priorities=priorities)
        )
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
    for name, nodes in effective.items():
        ranking = FrozenOrderedDict.of_pairs(priorities.get(name, ()))
        yield (
            name,
            FrozenList.of(
                (node, test_rank(node, ranking=ranking)) for node in nodes
            ),
        )
