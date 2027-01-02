from hypothesis import assume, given, strategies
from librarian.core.units import Unit
from librarian.core.verification import ScopeName
from standards_testkit.strategies import SCOPES
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, to

from checks.base.values import Finding, Verdict
from checks.plan.selection import credited
from checks.plan.units import named
from checks.runtime.units import by_place


def at_path(finding: Finding) -> tuple[Finding, FrozenList[str]]:
    match finding.path:
        case None:
            return finding, FrozenList()
        case path:
            return finding, FrozenList(str(path))


def has_path(finding: Finding) -> bool:
    return finding.path is not None


def others(
    charges: OrderedMapping[str, FrozenList[Finding]] | None,
    *,
    place: str,
) -> OrderedMapping[str, FrozenList[Finding]] | None:
    match charges:
        case None:
            return None
        case found:
            return FrozenOrderedDict.of_pairs(
                (where, each) for where, each in found.items() if where != place
            )


@given(
    strategies.from_type(FrozenList[Finding]),
    strategies.from_type(Finding).filter(has_path),
)
def test_a_finding_at_another_unit_leaves_each_unit_charge(
    findings: OrderedSequence[Finding],
    added: Finding,
) -> None:
    unit = str(added.path)
    before = by_place(FrozenList.of(at_path(hit) for hit in findings))
    after = by_place(FrozenList.of(at_path(hit) for hit in (*findings, added)))
    assert others(after, place=unit) == others(before, place=unit)


@given(
    strategies.from_type(Verdict),
    SCOPES,
    SCOPES,
    strategies.from_type(FrozenList[Finding]),
    strategies.from_type(Finding),
)
def test_a_finding_in_another_scope_leaves_the_credited_findings(
    verdict: Verdict,
    scope: ScopeName,
    other: ScopeName,
    findings: OrderedSequence[Finding],
    added: Finding,
) -> None:
    _ = assume(scope != other)
    original = FrozenList.of(findings)
    before = amend(
        verdict,
        to(
            Verdict,
            findings=original,
            owned=FrozenOrderedDict.of({scope: original}),
        ),
    )
    after = amend(
        before,
        to(
            Verdict,
            findings=FrozenList(*findings, added),
            owned=before.owned
            | FrozenOrderedDict.of({other: FrozenList(added)}),
        ),
    )
    assert (
        credited(after, scope=scope).findings
        == credited(before, scope=scope).findings
        == findings
    )


@given(strategies.from_type(Unit), strategies.from_type(Finding))
def test_findings_stay_attached_to_the_units_own_scope(
    unit: Unit,
    finding: Finding,
) -> None:
    scope = named(unit.subject)
    charged = by_place(FrozenList((finding, FrozenList(scope))))
    assert charged == FrozenOrderedDict.of({scope: FrozenList(finding)})
