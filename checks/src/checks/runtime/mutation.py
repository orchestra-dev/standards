from dataclasses import replace
from functools import partial
lazy from collections.abc import Iterable, Mapping, Sequence

from librarian.core.holds import Commit
from librarian.core.mutants import Killed, MutantKeys, Survived
from librarian.core.units import Change, Mutant, NamedTest
from librarian.shell.interfaces.library import mutations
from std.collections import FrozenList, FrozenOrderedDict
lazy from librarian.core.keys import Part
lazy from librarian.core.units import Unit
lazy from librarian.shell.interfaces.library import Keys

from checks.base.mutation import KilledBy, MutationPlan
from checks.runtime.mutation_coverage import candidate_coverage
from checks.runtime.units import stored, test_id
lazy from checks.base.mutation import Candidate, Observation
lazy from checks.plan.units import Keyed


def exact_units(
    candidates: Sequence[Candidate],
    *,
    scopes: Iterable[Keyed],
) -> FrozenOrderedDict[str, Unit]:
    return FrozenOrderedDict(
        (
            candidate.key,
            replace(unit, subject=replace(subject, mutation=mutation)),
        )
        for scope in scopes
        for unit in scope.keys
        if isinstance(subject := unit.subject, Mutant)
        if (
            ordered := FrozenList(
                each for each in candidates if each.scope == scope.scope
            )
        )
        for candidate, mutation in zip(
            ordered,
            mutations(
                Change(replaced=each.replaced, replacement=each.replacement)
                for each in ordered
            ),
            strict=True,
        )
    )


def selected_test(
    node: str,
    *,
    units: Iterable[Unit],
    part: Part,
) -> Unit | None:
    filename = node.partition("::")[0]
    candidates = FrozenOrderedDict(
        (unit, found)
        for unit in units
        if (found := test_id(unit.subject, part=part)) is not None
    )
    case = next(
        (
            unit
            for unit, candidate in candidates.items()
            if not isinstance(unit.subject, NamedTest)
            and (node == candidate or node.startswith(f"{candidate}["))
        ),
        None,
    )
    if case is not None:
        return case
    return next(
        (
            unit
            for unit, candidate in candidates.items()
            if isinstance(unit.subject, NamedTest) and candidate == filename
        ),
        None,
    )


def observed_fate(
    report: Observation,
    *,
    keyed: MutantKeys,
    part: Part,
) -> Killed | Survived | None:
    match report:
        case KilledBy(test=node):
            test = selected_test(node, units=keyed.kills, part=part)
            return Killed(by=test) if test is not None else None
        case finding:
            return Survived(finding=stored(finding, part=part))


def observe_mutations(
    observed: Mapping[str, Observation],
    *,
    keys: Keys,
    part: Part,
    commit: str,
    keyed: Mapping[str, MutantKeys],
) -> None:
    keys.observe_fates(
        FrozenOrderedDict(
            (known, fate)
            for name, report in observed.items()
            if (known := keyed.get(name)) is not None
            if (fate := observed_fate(report, keyed=known, part=part))
            is not None
        ),
        commit=Commit(commit),
    )


def plan_mutations(
    candidates: Sequence[Candidate],
    *,
    keys: Keys,
    part: Part,
    commit: str,
    scopes: Sequence[Keyed],
) -> MutationPlan:
    units = exact_units(candidates, scopes=scopes)
    keyed = keys.mutant_keys(units.values())
    available = FrozenOrderedDict(
        (unit, found)
        for unit, found in keyed.items()
        if isinstance(found, MutantKeys)
    )
    kept = keys.kept(available)
    return MutationPlan(
        kept=FrozenOrderedDict(
            (name, "killed" if isinstance(fate, Killed) else "survived")
            for name, unit in units.items()
            if (fate := kept.get(unit)) is not None
        ),
        coverage=candidate_coverage(units, keys=keys, part=part),
        observe=partial(
            observe_mutations,
            keys=keys,
            part=part,
            commit=commit,
            keyed=FrozenOrderedDict(
                (name, found)
                for name, unit in units.items()
                if (found := available.get(unit)) is not None
            ),
        ),
    )
