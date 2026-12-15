from hypothesis import given, strategies
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    ReadableMapping,
    ReadableSequence,
)
lazy from std.collections import OrderedMapping

from checks.base.values import Finding
from checks.runtime.units import by_place

from checks.base.values import Finding
from checks.runtime.units import by_place


def at_path(finding: Finding) -> tuple[Finding, FrozenList[str]]:
    match finding.path:
        case None:
            return finding, FrozenList()
        case path:
            return finding, FrozenList((str(path),))


def has_path(finding: Finding) -> bool:
    return finding.path is not None


def others(
    charges: ReadableMapping[str, ReadableSequence[Finding]] | None,
    *,
    place: str,
) -> OrderedMapping[str, ReadableSequence[Finding]] | None:
    match charges:
        case None:
            return None
        case found:
            return FrozenOrderedDict(
                (where, each) for where, each in found.items() if where != place
            )


@given(
    strategies.lists(strategies.from_type(Finding), max_size=5),
    strategies.from_type(Finding).filter(has_path),
)
def test_a_finding_at_another_unit_leaves_each_unit_charge(
    findings: ReadableSequence[Finding],
    added: Finding,
) -> None:
    unit = str(added.path)
    before = by_place(FrozenList(map(at_path, findings)))
    after = by_place(FrozenList(map(at_path, (*findings, added))))
    assert others(after, place=unit) == others(before, place=unit)
