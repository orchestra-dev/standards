from dataclasses import replace
from enum import Enum, auto
from functools import partial
from itertools import chain
from pathlib import PurePosixPath
from typing import Literal, final
lazy from collections.abc import Iterable, Iterator

from librarian.core.collection import collected_file
from librarian.core.digests import chunks_digest, content_digest
from librarian.core.holds import Commit, unit_key
from librarian.core.keys import Key
from librarian.core.mutants import Fate, Killed, MutantKeys, Survived
from librarian.core.units import Change, Composed, Mutant, NamedTest, Unit
from librarian.shell.interfaces.library import mutations
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record
from std.result import Ok
lazy from librarian.core.keys import Part
lazy from librarian.core.units import Check
lazy from librarian.shell.interfaces.library import Keys

from checks.base.mutation import DeferredKeying, KilledBy, MutationPlan
from checks.runtime.mutation_coverage import candidate_coverage
from checks.runtime.units import stored, test_cases, test_id, tracked, within
lazy from checks.base.git_index import Taken
lazy from checks.base.mutation import (
    Candidate,
    EffectiveCoverage,
    MutationSelection,
    Observation,
)
lazy from checks.plan.units import Keyed
lazy from checks.runtime.units import Opened


def exact_in(
    unit: Unit,
    *,
    subject: Mutant,
    ordered: OrderedSequence[Candidate],
) -> Iterator[tuple[str, Unit]]:
    names = FrozenOrderedDict(
        (index, each.key) for index, each in enumerate(ordered)
    )
    changes = mutations(
        Change(replaced=each.replaced, replacement=each.replacement)
        for each in ordered
    )
    yield from (
        (
            name,
            replace(unit, subject=replace(subject, mutation=mutation)),
        )
        for index, mutation in enumerate(changes)
        if (name := names.get(index)) is not None
    )


def exact_scope(
    scope: Keyed,
    *,
    ordered: OrderedSequence[Candidate],
) -> Iterator[tuple[str, Unit]]:
    yield from (
        entry
        for unit in scope.keys
        if isinstance(subject := unit.subject, Mutant)
        for entry in exact_in(unit, subject=subject, ordered=ordered)
    )


def exact_units(
    candidates: OrderedSequence[Candidate],
    *,
    scopes: Iterable[Keyed],
) -> OrderedMapping[str, Unit]:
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
    files: FrozenOrderedDict[PurePosixPath, Unit]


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
    missing: FrozenOrderedSet[str] = FrozenOrderedSet[str]()


def invocation_key(key: Key, *, execution: str) -> Key:
    return Key(
        content_digest(f"mutation-invocation:{execution}:{key}".encode())
    )


def member_key(key: Key, *, selectors: Iterable[str]) -> Key:
    return Key(
        content_digest(
            "\0".join(("mutation-membership", key, *selectors)).encode()
        )
    )


def covered_keys(
    known: MutantKeys,
    *,
    selectors: Iterable[str] | None,
    execution: str,
    part: Part,
) -> CoveredKeys:
    salted = FrozenOrderedDict(
        (unit, invocation_key(key, execution=execution))
        for unit, key in known.kills.items()
    )
    if selectors is None:
        return CoveredKeys(
            keyed=replace(known, kills=salted), coverage=KeyCoverage.PARTIAL
        )
    ordered = FrozenList(sorted(FrozenOrderedSet(selectors)))
    indexed = indexed_tests(salted, part=part)
    matched = FrozenOrderedDict(
        (node, selected_test(node, indexed=indexed)) for node in ordered
    )
    missing = FrozenOrderedSet(
        node for node, unit in matched.items() if unit is None
    )
    members = FrozenOrderedSet(matched.values())
    kills = FrozenOrderedDict(
        (unit, key) for unit, key in salted.items() if unit in members
    )
    full = known.full
    complete = not missing and isinstance(full, str)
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
        coverage=KeyCoverage.COMPLETE if complete else KeyCoverage.PARTIAL,
        missing=missing,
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
    return FrozenOrderedDict(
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


@final
@record
class PlannedMutation:
    name: str
    unit: Unit
    raw: MutantKeys
    covered: CoveredKeys


def selected_members(
    name: str,
    *,
    effective: EffectiveCoverage | None,
) -> FrozenList[str] | None:
    return effective.get(name) if effective is not None else None


def initially_keyed(
    units: OrderedMapping[str, Unit],
    *,
    library: Opened,
    selection: MutationSelection,
) -> Iterator[PlannedMutation]:
    keyed = library.keys.mutant_keys(units.values())
    yield from (
        PlannedMutation(
            name=name,
            unit=unit,
            raw=found,
            covered=covered_keys(
                found,
                selectors=selected_members(name, effective=selection.effective),
                execution=selection.execution,
                part=library.part,
            ),
        )
        for name, unit in units.items()
        if isinstance(found := keyed.get(unit), MutantKeys)
    )


def runtime_test(node: str, *, checking: Check, library: Opened) -> Unit | None:
    filename, _, _ = node.partition("::")
    file = tracked(
        library.keys.tree,
        path=within(library.part, path=PurePosixPath(filename)),
    )
    if file is None or not collected_file(
        file, collection=library.keys.session.collection
    ):
        return None
    known = indexed_tests(
        (
            Unit(check=checking, subject=each)
            for each in test_cases(file, keys=library.keys)
        ),
        part=library.part,
    )
    return selected_test(node, indexed=known)


def missing_tests(each: PlannedMutation) -> Iterator[tuple[Check, str]]:
    match each.unit.check.reach:
        case Composed(by=by):
            yield from ((by, node) for node in each.covered.missing)
        case _:
            return


def runtime_tests(
    planned: Iterable[PlannedMutation],
    *,
    library: Opened,
) -> Iterator[tuple[tuple[Check, str], Unit]]:
    missing = FrozenOrderedSet(
        item for each in planned for item in missing_tests(each)
    )
    return (
        ((by, node), test)
        for by, node in missing
        if (test := runtime_test(node, checking=by, library=library))
        is not None
    )


def runtime_snapshot(snapshot: Taken) -> str | None:
    match snapshot:
        case Ok(found):
            entries = (
                f"{entry.path}\0{entry.blob}\0{entry.mode}\0".encode(
                    errors="surrogateescape"
                )
                for entry in found.worktree
            )
            return chunks_digest(
                chain((b"mutation-runtime-snapshot",), entries)
            )
        case _:
            return None


def snapshot_key(key: Key, *, stamp: str) -> Key:
    return Key(content_digest(f"mutation-runtime-key:{stamp}:{key}".encode()))


@final
@record
class RuntimeEvidence:
    tests: FrozenOrderedDict[tuple[Check, str], Unit]
    keys: FrozenOrderedDict[Unit, Key]
    stamp: str


def runtime_evidence(
    planned: Iterable[PlannedMutation],
    *,
    library: Opened,
    snapshot: Taken,
) -> RuntimeEvidence | None:
    tests = FrozenOrderedDict(runtime_tests(planned, library=library))
    if not tests or not (stamp := runtime_snapshot(snapshot)):
        return None
    keyed = library.keys.unit_keys(FrozenOrderedSet(tests.values()))
    return RuntimeEvidence(
        tests=tests,
        keys=FrozenOrderedDict(
            (unit, recorded)
            for unit, recorded in keyed.items()
            if isinstance(recorded, str)
        ),
        stamp=stamp,
    )


def runtime_kills(
    each: PlannedMutation,
    *,
    evidence: RuntimeEvidence,
    keys: Keys,
) -> OrderedMapping[Unit, Key]:
    inputs = each.raw.inputs
    return FrozenOrderedDict(
        (
            test,
            snapshot_key(
                unit_key(
                    each.unit,
                    reads=FrozenList(
                        (inputs, key) if inputs is not None else (key,)
                    ),
                    pins=keys.session.pins,
                ),
                stamp=evidence.stamp,
            ),
        )
        for match in missing_tests(each)
        if (test := evidence.tests.get(match)) is not None
        if (key := evidence.keys.get(test)) is not None
    )


def with_runtime_keys(
    each: PlannedMutation,
    *,
    evidence: RuntimeEvidence,
    library: Opened,
    selection: MutationSelection,
) -> CoveredKeys:
    added = runtime_kills(each, evidence=evidence, keys=library.keys)
    if not added:
        return each.covered
    full = each.raw.full
    return covered_keys(
        replace(
            each.raw,
            full=snapshot_key(
                member_key(full, selectors=FrozenList(sorted(added.values()))),
                stamp=evidence.stamp,
            )
            if isinstance(full, str)
            else full,
            kills=each.raw.kills | added,
        ),
        selectors=selected_members(each.name, effective=selection.effective),
        execution=selection.execution,
        part=library.part,
    )


def keyed_mutations(
    units: OrderedMapping[str, Unit],
    *,
    library: Opened,
    selection: MutationSelection,
    snapshot: Taken,
) -> OrderedMapping[str, CoveredKeys]:
    planned = FrozenList(
        initially_keyed(units, library=library, selection=selection)
    )
    evidence = runtime_evidence(planned, library=library, snapshot=snapshot)
    return FrozenOrderedDict(
        (
            each.name,
            with_runtime_keys(
                each, evidence=evidence, library=library, selection=selection
            )
            if evidence is not None and each.covered.missing
            else each.covered,
        )
        for each in planned
    )


def plan_mutations(
    selection: MutationSelection,
    *,
    library: Opened,
    commit: str,
    scopes: OrderedSequence[Keyed],
    snapshot: Taken,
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
    known = keyed_mutations(
        units, library=library, selection=selection, snapshot=snapshot
    )
    return MutationPlan(
        kept=FrozenOrderedDict(kept_mutations(known, units=units, keys=keys))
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
