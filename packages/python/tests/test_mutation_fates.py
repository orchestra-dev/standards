from enum import Enum, auto
from json import dumps
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.mutation import (
    ImmediateKeying,
    KilledBy,
    MutationPlan,
    MutationSelection,
    Tally,
)
from checks.base.values import Finding
from checks.plan.declaration import Definition
from librarian.core.verification import ScopeName
from standards_testkit.helpers import ok
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err, Ok
from std.runtime import run
from std.schema import Malformed
lazy from checks.base.mutation import EffectiveCoverage
lazy from std.collections import OrderedSequence

from standards_python.languages.mutation_fates import (
    MUTMUT_VERSION,
    CoverageMembership,
    MutantFilterCounts,
    filtered_sources,
    measured_scopes,
    module_metadata,
    mutation_observations,
    mutation_work,
    reused,
    scanned_sources,
    verified_membership,
    within_budget,
)
from standards_python.rules.mutmut import (
    MutmutMetadata,
    MutmutRun,
    judge_mutmut,
)


def ignore_observations(_observed: object) -> None:
    return None


def definition() -> Definition:
    return Definition(
        scope=ScopeName("src/app.py::f"),
        path=PurePosixPath("src/app.py"),
        name=FrozenList(("f",)),
        first=1,
        last=2,
    )


@pytest.mark.parametrize(
    "path",
    FrozenList((
        PurePosixPath("mutants/src/app.py.changes"),
        PurePosixPath("mutants/src/app.py.meta"),
        MUTMUT_VERSION,
    )),
)
def test_mutation_work_rejects_invalid_utf8_artifacts(
    tmp_path: Path,
    *,
    path: PurePosixPath,
) -> None:
    artifact = tmp_path / path
    artifact.parent.mkdir(parents=True)
    _ = artifact.write_bytes(b"\xff")

    def unexpected(_selection: MutationSelection) -> MutationPlan:
        pytest.fail("malformed mutation inputs must stop planning")

    found = mutation_work(
        tmp_path,
        definitions=(definition(),),
        plan_mutations=unexpected,
        coverage=CoverageMembership(),
    )
    assert isinstance(found, Err)
    assert isinstance(found.error, Malformed)
    assert found.error.message.startswith(f"{path} is not UTF-8")


class MembershipOrigin(Enum):
    NATIVE = auto()
    RECORDED = auto()


@pytest.mark.parametrize(
    "origin", FrozenList((MembershipOrigin.NATIVE, MembershipOrigin.RECORDED))
)
def test_work_selects_protocol_string_mutants_without_kept_fates(
    tmp_path: Path,
    *,
    origin: MembershipOrigin,
) -> None:
    names = FrozenList(f"app.x_f__mutmut_{n}" for n in range(1, 4))
    survived, killed, stale = names
    changes = FrozenOrderedDict(
        (
            key,
            FrozenOrderedDict.of({
                "before": '"init"',
                "after": f'"XXinit{n}XX"',
                "line": 2,
                "column": 11,
            }),
        )
        for n, key in enumerate(names, start=2)
    )
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "mutants/checks-mutmut-version": "3.10.0",
            "mutants/src/app.py.meta": dumps(
                FrozenOrderedDict.of({
                    "exit_code_by_key": FrozenOrderedDict(
                        (name, None) for name in names
                    ),
                }),
                default=dict,
            ),
            "mutants/src/app.py.changes": dumps(changes, default=dict),
        }),
    )

    def planned(selection: MutationSelection) -> MutationPlan:
        assert isinstance(selection.keying, ImmediateKeying)
        assert FrozenList(each.key for each in selection.candidates) == names
        assert selection.effective == FrozenOrderedDict(
            (key, ("tests/test_app.py::test_value",)) for key in names
        )
        return MutationPlan(
            kept=FrozenOrderedDict((
                (survived, "survived"),
                (killed, "killed"),
            )),
            coverage=FrozenOrderedDict(),
            observe=ignore_observations,
        )

    membership: EffectiveCoverage = FrozenOrderedDict((
        ("app.x_f", FrozenList(("tests/test_app.py::test_value",))),
    ))
    work = ok(
        mutation_work(
            tmp_path,
            definitions=(definition(),),
            plan_mutations=planned,
            coverage=(
                CoverageMembership(native=membership)
                if origin is MembershipOrigin.NATIVE
                else CoverageMembership(recorded=membership)
            ),
        )
    )
    assert work.selected == (stale,)
    recorded = ok(
        module_metadata(tmp_path, modules=(PurePosixPath("src/app.py"),))
    )
    found = reused(
        recorded,
        work=work,
    )
    loaded = found.get(PurePosixPath("mutants/src/app.py.meta"))
    assert loaded is not None
    assert ok(loaded).exit_code_by_key == FrozenOrderedDict((
        (survived, 0),
        (killed, 1),
        (stale, None),
    ))
    ran = MutmutRun(
        metadata=FrozenOrderedDict.of({
            PurePosixPath("mutants/src/app.py.meta"): Ok(
                MutmutMetadata(
                    exit_code_by_key=FrozenOrderedDict.of({
                        survived: 0,
                        killed: 1,
                        stale: 1,
                    }),
                    durations_by_key=FrozenOrderedDict.of({
                        survived: 60.0,
                        killed: 20.0,
                        stale: 2.0,
                    }),
                )
            ),
        }),
    )
    scores = ok(judge_mutmut(ran, definitions=(definition(),)))
    assert FrozenOrderedDict(measured_scopes(scores, run=ran, work=work)) == (
        FrozenOrderedDict.of({"src/app.py::f": 2})
    )
    assert FrozenOrderedDict(measured_scopes(scores, run=ran, work=None)) == (
        FrozenOrderedDict.of({"src/app.py::f": 82})
    )


def test_observations_keep_confirmed_fates_and_leave_unknown_results_unrecorded(
    tmp_path: Path,
) -> None:
    killed, survived = "app.x_f__mutmut_1", "app.x_f__mutmut_2"
    timeout, crashed, unrun = (
        "app.x_f__mutmut_3",
        "app.x_f__mutmut_4",
        "app.x_f__mutmut_5",
    )
    node = "tests/test_app.py::test_f[case::extra]"
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "mutants/src/app.py.meta": dumps(
                FrozenOrderedDict.of({
                    "exit_code_by_key": FrozenOrderedDict((
                        (killed, 1),
                        (survived, 0),
                        (timeout, 36),
                        (crashed, 3),
                        (unrun, 0),
                    )),
                }),
                default=dict,
            ),
            "killers/ee06f9640cd7a6a4b07543308441474f3405c27e4f4519f38bbafdcddd7e5006": node,
        }),
    )
    metadata = ok(
        module_metadata(tmp_path, modules=(PurePosixPath("src/app.py"),))
    )
    ran = MutmutRun(metadata=FrozenOrderedDict.of(metadata))
    assert mutation_observations(
        ran,
        definitions=(definition(),),
        selected=FrozenOrderedSet((killed, survived, timeout, crashed)),
        killers=tmp_path / "killers",
    ) == FrozenOrderedDict((
        (killed, KilledBy(test=node)),
        (
            survived,
            Finding(
                rule="mutation",
                message="app.x_f__mutmut_2: survived",
                path=PurePosixPath("src/app.py"),
                line=1,
            ),
        ),
    ))


@pytest.mark.parametrize(
    ("seconds", "expected"),
    FrozenList(((119, (definition(),)), (120, (definition(),)), (121, ()))),
)
def test_an_overrun_cannot_leave_reusable_mutant_observations(
    seconds: int,
    expected: OrderedSequence[Definition],
) -> None:
    target = definition()
    eligible = within_budget(
        (target,),
        durations=FrozenOrderedDict(((target.scope, seconds),)),
        limit=120,
    )
    assert FrozenList(eligible) == expected


def test_recorded_membership_never_proves_unseen_functions() -> None:
    assert (
        verified_membership(
            ("app.x_f__mutmut_1", "app.x_g__mutmut_1"),
            native=None,
            recorded=FrozenOrderedDict((("app.x_f", FrozenList[str]()),)),
        )
        is None
    )


def test_recorded_membership_keeps_tests_for_an_iterator_of_mutant_keys() -> (
    None
):
    key = "app.x_f__mutmut_1"
    tests = FrozenList(("tests/test_app.py::test_f",))
    found = verified_membership(
        iter((key,)),
        native=None,
        recorded=FrozenOrderedDict.of({"app.x_f": tests}),
    )
    assert found == FrozenOrderedDict.of({key: tests})


GENERATED: Final = """def x_f__mutmut_orig(x: int) -> int:
    return g(x)

def x_f__mutmut_1(x: int) -> int:
    return g(None)

def x_f__mutmut_2(x: int) -> int:
    return g(x)

def x_f__mutmut_3(x: int) -> int:
    return g(x + 1)
"""


def test_filtered_mutants_run_no_test_and_type_kills_count_as_kills(
    tmp_path: Path,
) -> None:
    names = FrozenList(f"app.x_f__mutmut_{n}" for n in range(1, 4))
    rejected, equivalent, kept = names
    meta = tmp_path / "mutants/src/app.py.meta"
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "mutants/checks-mutmut-version": "3.10.0",
            "mutants/src/app.py": GENERATED,
            "mutants/src/app.py.meta": dumps(
                FrozenOrderedDict.of({
                    "exit_code_by_key": FrozenOrderedDict(
                        (name, None) for name in names
                    ),
                    "hash_by_function_name": FrozenOrderedDict.of({"x_f": "h"}),
                }),
                default=dict,
            ),
        }),
    )
    rejection = Finding(
        rule="reportArgumentType",
        message='Argument of type "None" cannot be assigned to parameter "x"',
        path=PurePosixPath("mutants/src/app.py"),
        line=5,
    )
    scanned = scanned_sources(tmp_path)
    assert ok(scanned > run(core_limit=1)) == (
        PurePosixPath("mutants/src/app.py"),
    )
    filtered = filtered_sources(tmp_path, findings=(rejection,))
    assert ok(filtered > run(core_limit=1)) == MutantFilterCounts(
        killed_by_types=1, same_bytecode=1, remaining=1
    )
    stored = meta.read_text(encoding="utf-8")
    assert "hash_by_function_name" in stored
    assert rejected in stored
    assert equivalent not in stored

    def empty_plan(_selection: MutationSelection) -> MutationPlan:
        return MutationPlan(
            kept=FrozenOrderedDict(),
            coverage=FrozenOrderedDict(),
            observe=ignore_observations,
        )

    work = ok(
        mutation_work(
            tmp_path,
            definitions=(definition(),),
            plan_mutations=empty_plan,
            coverage=CoverageMembership(),
        )
    )
    assert work.selected == (kept,)
    metadata = ok(
        module_metadata(tmp_path, modules=(PurePosixPath("src/app.py"),))
    )
    judged = judge_mutmut(
        MutmutRun(metadata=FrozenOrderedDict.of(metadata)),
        definitions=(definition(),),
    )
    scores = ok(judged)
    assert FrozenList(
        (score.tally, score.killed_by_types) for score in scores
    ) == ((Tally(killed=1), 1),)
