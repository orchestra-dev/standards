from dataclasses import replace
from functools import partial
from hashlib import sha256
from typing import Literal, final
lazy from collections.abc import Iterable, Mapping, Sequence

from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.core.mutants import Killed, MutantKeys, Survived
from librarian.core.units import Change, Mutant, NamedTest
from librarian.shell.interfaces.library import mutations
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from librarian.core.keys import Part
lazy from librarian.core.units import Unit
lazy from librarian.shell.interfaces.library import Keys

from checks.base.mutation import KilledBy, MutationPlan
from checks.runtime.mutation_coverage import candidate_coverage
from checks.runtime.units import stored, test_id
lazy from checks.base.mutation import Candidate, MutationSelection, Observation
lazy from checks.plan.units import Keyed
lazy from checks.runtime.units import Opened


def exact_in(
    unit: Unit, *, subject: Mutant, ordered: Sequence[Candidate]
) -> FrozenList[tuple[str, Unit]]:
    names = FrozenOrderedDict(
        (index, each.key) for index, each in enumerate(ordered)
    )
    changes = mutations(
        Change(replaced=each.replaced, replacement=each.replacement)
        for each in ordered
    )
    return FrozenList(
        (
            name,
            replace(unit, subject=replace(subject, mutation=mutation)),
        )
        for index, mutation in enumerate(changes)
        if (name := names.get(index)) is not None
    )


def exact_scope(
    scope: Keyed, *, ordered: Sequence[Candidate]
) -> FrozenList[tuple[str, Unit]]:
    return FrozenList(
        entry
        for unit in scope.keys
        if isinstance(subject := unit.subject, Mutant)
        for entry in exact_in(unit, subject=subject, ordered=ordered)
    )


def exact_units(
    candidates: Sequence[Candidate], *, scopes: Iterable[Keyed]
) -> FrozenOrderedDict[str, Unit]:
    return FrozenOrderedDict(
        entry
        for scope in scopes
        for entry in exact_scope(
            scope,
            ordered=FrozenList(
                each for each in candidates if each.scope == scope.scope
            ),
        )
    )


@final
@record
class TestIndex:
    cases: FrozenOrderedDict[str, Unit]
    files: FrozenOrderedDict[str, Unit]


def indexed_tests(units: Iterable[Unit], *, part: Part) -> TestIndex:
    named = FrozenList(
        (name, unit)
        for unit in units
        if (name := test_id(unit.subject, part=part)) is not None
    )
    return TestIndex(
        cases=FrozenOrderedDict(
            (name, unit)
            for name, unit in reversed(named)
            if not isinstance(unit.subject, NamedTest)
        ),
        files=FrozenOrderedDict(
            (name, unit)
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
        or indexed.files.get(filename)
    )


@final
@record
class CoveredKeys:
    keyed: MutantKeys
    complete: bool


def invocation_key(key: Key, *, execution: str) -> Key:
    return Key(
        sha256(f"mutation-invocation:{execution}:{key}".encode()).hexdigest()
    )


def member_key(key: Key, *, selectors: Sequence[str]) -> Key:
    return Key(
        sha256(
            "\0".join(("mutation-membership", key, *selectors)).encode()
        ).hexdigest()
    )


def covered_keys(
    known: MutantKeys,
    *,
    selectors: Sequence[str] | None,
    execution: str,
    part: Part,
) -> CoveredKeys:
    salted = FrozenOrderedDict(
        (unit, invocation_key(key, execution=execution))
        for unit, key in known.kills.items()
    )
    if selectors is None:
        return CoveredKeys(keyed=replace(known, kills=salted), complete=False)
    ordered = FrozenList(sorted(FrozenOrderedSet(selectors)))
    indexed = indexed_tests(salted, part=part)
    members = FrozenOrderedSet(
        selected_test(node, indexed=indexed) for node in ordered
    )
    kills = FrozenOrderedDict(
        (unit, key) for unit, key in salted.items() if unit in members
    )
    full = known.full
    complete = None not in members and isinstance(full, str)
    return CoveredKeys(
        keyed=replace(
            known,
            kills=kills,
            full=member_key(
                invocation_key(full, execution=execution), selectors=ordered
            )
            if complete and isinstance(full, str)
            else full,
        ),
        complete=complete,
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
                if known.complete
                else None
            )


def mutation_observed(
    report: Mapping[str, Observation],
    *,
    part: Part,
    keyed: Mapping[str, CoveredKeys],
) -> FrozenOrderedDict[MutantKeys, Killed | Survived]:
    return FrozenOrderedDict(
        (known.keyed, fate)
        for name, result in report.items()
        if (known := keyed.get(name)) is not None
        if (fate := observed_fate(result, known=known, part=part)) is not None
    )


def observe_mutations(
    observed: Mapping[str, Observation],
    *,
    keys: Keys,
    part: Part,
    commit: str,
    keyed: Mapping[str, CoveredKeys],
) -> None:
    keys.observe_fates(
        mutation_observed(observed, part=part, keyed=keyed),
        commit=Commit(commit),
    )


def kept_mutations(
    known: Mapping[str, CoveredKeys],
    *,
    units: Mapping[str, Unit],
    keys: Keys,
) -> FrozenOrderedDict[str, Literal["killed", "survived"]]:
    available = FrozenOrderedDict(
        (unit, found)
        for name, unit in units.items()
        if (found := known.get(name)) is not None
    )
    kept = keys.kept(
        FrozenOrderedDict(
            (unit, found.keyed) for unit, found in available.items()
        )
    )
    return FrozenOrderedDict(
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
        case Survived() if known is not None and known.complete:
            return "survived"
        case _:
            return None


def keyed_mutations(
    units: Mapping[str, Unit],
    *,
    keys: Keys,
    part: Part,
    selection: MutationSelection,
) -> FrozenOrderedDict[str, CoveredKeys]:
    keyed = keys.mutant_keys(units.values())
    return FrozenOrderedDict(
        (
            name,
            covered_keys(
                found,
                selectors=effective.get(name)
                if (effective := selection.effective) is not None
                else None,
                execution=selection.execution,
                part=part,
            ),
        )
        for name, unit in units.items()
        if isinstance(found := keyed.get(unit), MutantKeys)
    )


def plan_mutations(
    selection: MutationSelection,
    *,
    library: Opened,
    commit: str,
    scopes: Sequence[Keyed],
) -> MutationPlan:
    keys, part = library.keys, library.part
    units = exact_units(selection.candidates, scopes=scopes)
    known = keyed_mutations(units, keys=keys, part=part, selection=selection)
    return MutationPlan(
        kept=kept_mutations(known, units=units, keys=keys)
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
