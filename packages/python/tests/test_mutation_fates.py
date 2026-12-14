from json import dumps
from pathlib import Path, PurePosixPath

from checks.base.mutation import (
    KilledBy,
    MutationPlan,
    MutationSelection,
)
from checks.base.values import Finding
from checks.plan.declaration import Definition
from standards_testkit.helpers import ok
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages.mutation_fates import (
    module_metadata,
    mutation_observations,
    mutation_work,
    reused,
)
from standards_python.languages.mutmut_killers import killer_filename
from standards_python.rules.mutmut import MutmutRun


def ignore_observations(_observed: object) -> None:
    return None


def definition() -> Definition:
    return Definition(
        scope="src/app.py::f",
        path="src/app.py",
        name=FrozenList(("f",)),
        first=1,
        last=2,
    )


def test_work_runs_only_mutants_without_kept_fates(tmp_path: Path) -> None:
    names = FrozenList(f"app.x_f__mutmut_{n}" for n in range(1, 4))
    survived, killed, stale = names
    source = "def f():\n    return 1\n"
    replaced = FrozenOrderedDict(
        (
            key,
            f"--- a\n+++ a\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return {n}",
        )
        for n, key in enumerate(names, start=2)
    )
    write(
        tmp_path,
        files=FrozenOrderedDict({
            "src/app.py": source,
            "mutants/checks-mutmut-version": "3.10.0",
            "mutants/src/app.py.meta": dumps(
                FrozenOrderedDict({
                    "exit_code_by_key": FrozenOrderedDict(
                        (name, None) for name in names
                    ),
                    "source_span_by_key": FrozenOrderedDict(
                        (name, (2, 11, 2, 12)) for name in names
                    ),
                }),
                default=dict,
            ),
            "mutants/src/app.py.diffs": dumps(replaced, default=dict),
        }),
    )

    def planned(selection: MutationSelection) -> MutationPlan:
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

    work = ok(
        mutation_work(
            str(tmp_path),
            definitions=(definition(),),
            plan_mutations=planned,
            effective=FrozenOrderedDict((
                ("app.x_f", ("tests/test_app.py::test_value",)),
            )),
        )
    )
    assert work.selected == (stale,)
    found = reused(
        module_metadata(str(tmp_path), modules=("src/app.py",)), work=work
    )
    loaded = found.get("mutants/src/app.py.meta")
    assert loaded is not None
    assert ok(loaded).exit_code_by_key == FrozenOrderedDict((
        (survived, 0),
        (killed, 1),
        (stale, None),
    ))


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
        files=FrozenOrderedDict({
            "mutants/src/app.py.meta": dumps(
                FrozenOrderedDict({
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
            f"killers/{killer_filename(killed)}": node,
        }),
    )
    ran = MutmutRun(
        metadata=module_metadata(str(tmp_path), modules=("src/app.py",))
    )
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
