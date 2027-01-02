from enum import Enum, auto
from functools import partial
from pathlib import PurePosixPath
from typing import Literal, final
lazy from collections.abc import Iterable, Iterator

from librarian.core.holds import Commit
from librarian.core.keys import Invocation, Key
from librarian.core.mutants import Fate, Killed, MutantKeys, Survived
from librarian.core.units import Change, Check, Mutant, NamedTest, Unit
from librarian.shell.interfaces.library import mutations
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import amend, record, to
lazy from librarian.core.keys import Part
lazy from librarian.core.verification import Planned
lazy from librarian.shell.interfaces.library import Keys

from checks.base.mutation import DeferredKeying, KilledBy, MutationPlan
from checks.runtime.mutation_coverage import candidate_coverage
from checks.runtime.units import stored, test_id
lazy from checks.base.mutation import (
    Candidate,
    EffectiveCoverage,
    MutationSelection,
    Observation,
)
lazy from checks.runtime.units import Opened


def exact_in(
    unit: Unit,
    *,
    subject: Mutant,
    ordered: OrderedSequence[Candidate],
) -> Iterator[tuple[str, Unit]]:
    names = FrozenOrderedDict.of_pairs(
        (index, each.key) for index, each in enumerate(ordered)
    )
    changes = mutations(
        Change(replaced=each.replaced, replacement=each.replacement)
        for each in ordered
    )
    yield from (
        (
            name,
            amend(
                unit,
                to(Unit, subject=amend(subject, to(Mutant, mutation=mutation))),
            ),
        )
        for index, mutation in enumerate(changes)
        if (name := names.get(index)) is not None
    )


def exact_scope(
    scope: Planned,
    *,
    ordered: OrderedSequence[Candidate],
) -> Iterator[tuple[str, Unit]]:
    match scope.unit.subject:
        case Mutant() as subject:
            yield from exact_in(scope.unit, subject=subject, ordered=ordered)
        case _:
            return


def exact_units(
    candidates: OrderedSequence[Candidate],
    *,
    scopes: Iterable[Planned],
) -> OrderedMapping[str, Unit]:
    return FrozenOrderedDict.of_pairs(
        entry
        for scope in scopes
        for entry in exact_scope(
            scope,
            ordered=FrozenList.of(
                each for each in candidates if each.scope == scope.scope
            ),
        )
    )


@final
@record
class TestIndex:
    cases: FrozenOrderedDict[str, Unit]
    files: FrozenOrderedDict[PurePosixPath, Unit]


def indexed_tests(units: Iterable[Unit], *, part: Part) -> TestIndex:
    named = FrozenList.of(
        (name, unit)
        for unit in units
        if (name := test_id(unit.subject, part=part)) is not None
    )
    return TestIndex(
        cases=FrozenOrderedDict.of_pairs(
            (name, unit)
            for name, unit in reversed(named)
            if not isinstance(unit.subject, NamedTest)
        ),
        files=FrozenOrderedDict.of_pairs(
            (PurePosixPath(name), unit)
            for name, unit in reversed(named)
            if isinstance(unit.subject, NamedTest)
        ),
    )


def selected_test(node: str, *, indexed: TestIndex) -> Unit | None:
    filename, separator, case = node.partition("::")
    base, _, _ = case.partition("[")
    return (
        indexed.cases.get(node)
        or indexed.cases.get(f"{filename}{separator}{base}")
        or indexed.files.get(PurePosixPath(filename))
    )


class KeyCoverage(Enum):
    PARTIAL = auto()
    COMPLETE = auto()


@final
@record
class CoveredKeys:
    keyed: MutantKeys
    coverage: KeyCoverage


def invocation(
    unit: Unit,
    *,
    execution: str,
    selectors: Iterable[str] | None = None,
) -> Unit:
    match unit.check.invocation:
        case Invocation(arguments=arguments):
            original = arguments
        case _:
            return unit
    members = (
        ("membership", *sorted(FrozenOrderedSet.of(selectors)))
        if selectors is not None
        else ()
    )
    call = Invocation(
        arguments=FrozenList(*original, "execution", execution, *members)
    )
    return amend(
        unit, to(Unit, check=amend(unit.check, to(Check, invocation=call)))
    )


def covered_keys(
    known: MutantKeys,
    *,
    selectors: Iterable[str] | None,
    part: Part,
    audited: OrderedSet[Key],
) -> CoveredKeys:
    indexed = indexed_tests(known.kills, part=part)
    selected = (
        FrozenOrderedSet.of(
            selected_test(node, indexed=indexed) for node in selectors
        )
        if selectors is not None
        else FrozenOrderedSet[Unit | None]()
    )
    tests = FrozenOrderedDict.of_pairs(
        (unit, key)
        for unit, key in known.tests.items()
        if unit in selected and key in audited
    )
    kills = FrozenOrderedDict.of_pairs(
        (unit, key) for unit, key in known.kills.items() if unit in tests
    )
    complete = (
        bool(kills)
        and len(kills) == len(selected) == len(known.tests)
        and isinstance(known.full, str)
    )
    return CoveredKeys(
        keyed=amend(known, to(MutantKeys, kills=kills, tests=tests)),
        coverage=KeyCoverage.COMPLETE if complete else KeyCoverage.PARTIAL,
    )


def observed_fate(
    report: Observation,
    *,
    known: CoveredKeys,
    part: Part,
) -> Killed | Survived | None:
    match report:
        case KilledBy(test=node):
            test = selected_test(
                node, indexed=indexed_tests(known.keyed.kills, part=part)
            )
            return Killed(by=test) if test is not None else None
        case finding:
            return (
                Survived(finding=stored(finding, part=part))
                if known.coverage is KeyCoverage.COMPLETE
                else None
            )


def mutation_observed(
    report: OrderedMapping[str, Observation],
    *,
    part: Part,
    keyed: OrderedMapping[str, CoveredKeys],
) -> OrderedMapping[MutantKeys, Fate]:
    return FrozenOrderedDict.of_pairs(
        (known.keyed, fate)
        for name, result in report.items()
        if (known := keyed.get(name)) is not None
        if (fate := observed_fate(result, known=known, part=part)) is not None
    )


def observe_mutations(
    observed: OrderedMapping[str, Observation],
    *,
    keys: Keys,
    part: Part,
    commit: str,
    keyed: OrderedMapping[str, CoveredKeys],
) -> None:
    keys.observe_fates(
        mutation_observed(observed, part=part, keyed=keyed),
        commit=Commit(commit),
    )


def kept_mutations(
    known: OrderedMapping[str, CoveredKeys],
    *,
    units: OrderedMapping[str, Unit],
    keys: Keys,
) -> Iterator[tuple[str, Literal["killed", "survived"]]]:
    available = FrozenOrderedDict.of_pairs(
        (unit, found)
        for name, unit in units.items()
        if (found := known.get(name)) is not None
    )
    kept = keys.kept(
        FrozenOrderedDict.of_pairs(
            (unit, found.keyed) for unit, found in available.items()
        )
    )
    return (
        (name, outcome)
        for name, unit in units.items()
        if (outcome := kept_status(kept.get(unit), known=available.get(unit)))
        is not None
    )


def kept_status(
    fate: Killed | Survived | None,
    *,
    known: CoveredKeys | None,
) -> Literal["killed", "survived"] | None:
    match fate:
        case Killed():
            return "killed"
        case Survived() if (
            known is not None and known.coverage is KeyCoverage.COMPLETE
        ):
            return "survived"
        case _:
            return None


def selected_members(
    name: str,
    *,
    effective: EffectiveCoverage | None,
) -> FrozenList[str] | None:
    return effective.get(name) if effective is not None else None


def bound_mutations(
    units: OrderedMapping[str, Unit],
    *,
    selection: MutationSelection,
) -> OrderedMapping[str, Unit]:
    return FrozenOrderedDict.of_pairs(
        (name, invocation(unit, execution=selection.execution))
        for name, unit in units.items()
    )


def authorized(
    units: OrderedMapping[str, Unit],
    *,
    library: Opened,
) -> OrderedMapping[str, MutantKeys]:
    approved = library.keys.mutant_keys(
        units.values(), enforced=library.enforced
    )
    return FrozenOrderedDict.of_pairs(
        (name, found)
        for name, unit in units.items()
        if isinstance(found := approved.get(unit), MutantKeys)
    )


def keyed_mutations(
    units: OrderedMapping[str, Unit],
    *,
    library: Opened,
    selection: MutationSelection,
) -> OrderedMapping[str, CoveredKeys]:
    if not library.enforced:
        return FrozenOrderedDict()
    witnesses = authorized(
        bound_mutations(units, selection=selection), library=library
    )
    grouped = FrozenOrderedDict.of_pairs(
        (
            name,
            invocation(
                unit, execution=selection.execution, selectors=selectors
            ),
        )
        for name, unit in units.items()
        if (selectors := selected_members(name, effective=selection.effective))
        is not None
    )
    survivors = authorized(grouped, library=library)
    tests = FrozenOrderedSet.of(
        key for known in witnesses.values() for key in known.tests.values()
    )
    audited = FrozenOrderedSet.of(
        key
        for key, entry in library.keys.pytest.audited_outcomes(tests).items()
        if entry is not None
    )
    return FrozenOrderedDict.of_pairs(
        (
            name,
            covered_keys(
                amend(known, to(MutantKeys, full=survivor.full)),
                selectors=selected_members(name, effective=selection.effective),
                part=library.part,
                audited=audited,
            ),
        )
        for name, known in witnesses.items()
        if (survivor := survivors.get(name)) is not None
    )


def plan_mutations(
    selection: MutationSelection,
    *,
    library: Opened,
    commit: str,
    scopes: OrderedSequence[Planned],
) -> MutationPlan:
    keys, part = library.keys, library.part
    units = exact_units(selection.candidates, scopes=scopes)
    match selection.keying:
        case DeferredKeying():
            return MutationPlan(
                kept=FrozenOrderedDict(),
                coverage=candidate_coverage(units, keys=keys, part=part),
                observe=ignore_observations,
            )
        case _:
            pass
    known = keyed_mutations(units, library=library, selection=selection)
    return MutationPlan(
        kept=FrozenOrderedDict.of_pairs(
            kept_mutations(known, units=units, keys=keys)
        )
        if selection.effective is not None
        else FrozenOrderedDict(),
        coverage=candidate_coverage(
            units, keys=keys, part=part, effective=selection.effective
        ),
        observe=partial(
            observe_mutations,
            keys=keys,
            part=part,
            commit=commit,
            keyed=known,
        ),
    )


def ignore_observations(_observed: OrderedMapping[str, Observation]) -> None:
    return
