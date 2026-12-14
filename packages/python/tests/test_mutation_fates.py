from json import dumps
from pathlib import Path, PurePosixPath
lazy from collections.abc import Sequence

from checks.base.mutation import Candidate, KilledBy, MutationPlan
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
    source = "def f():\n    return 1\n"
    replaced = {
        key: f"--- a\n+++ a\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return {n}"
        for n, key in enumerate(names, start=2)
    }
    write(
        tmp_path,
        files=FrozenOrderedDict({
            "src/app.py": source,
            "mutants/checks-mutmut-version": "3.10.0",
            "mutants/src/app.py.meta": dumps({
                "exit_code_by_key": dict.fromkeys(names),
                "source_span_by_key": dict.fromkeys(names, (2, 11, 2, 12)),
            }),
            "mutants/src/app.py.diffs": dumps(replaced),
        }),
    )

    def planned(candidates: Sequence[Candidate]) -> MutationPlan:
        assert FrozenList(each.key for each in candidates) == names
        return MutationPlan(
            kept=FrozenOrderedDict((
                (names[0], "survived"),
                (names[1], "killed"),
            )),
            coverage=FrozenOrderedDict((name, FrozenList()) for name in names),
            observe=ignore_observations,
        )

    work = ok(
        mutation_work(
            str(tmp_path),
            definitions=(definition(),),
            plan_mutations=planned,
        )
    )
    assert work.selected == (names[2],)
    found = reused(
        module_metadata(str(tmp_path), modules=("src/app.py",)), work=work
    )
    assert ok(found["mutants/src/app.py.meta"]).exit_code_by_key == {
        names[0]: 0,
        names[1]: 1,
        names[2]: None,
    }


def test_observations_keep_confirmed_fates_and_leave_unknown_results_unrecorded(
    tmp_path: Path,
) -> None:
    names = FrozenList(f"app.x_f__mutmut_{n}" for n in range(1, 6))
    node = "tests/test_app.py::test_f[case::extra]"
    write(
        tmp_path,
        files=FrozenOrderedDict({
            "mutants/src/app.py.meta": dumps({
                "exit_code_by_key": dict(
                    zip(names, (1, 0, 36, 3, 0), strict=True)
                ),
            }),
            f"killers/{killer_filename(names[0])}": node,
        }),
    )
    ran = MutmutRun(
        metadata=module_metadata(str(tmp_path), modules=("src/app.py",))
    )
    assert mutation_observations(
        ran,
        definitions=(definition(),),
        selected=FrozenOrderedSet(names[:-1]),
        killers=tmp_path / "killers",
        external_coverage=True,
    ) == {
        names[0]: KilledBy(test=node),
        names[1]: Finding(
            rule="mutation",
            message="app.x_f__mutmut_2: survived",
            path=PurePosixPath("src/app.py"),
            line=1,
        ),
    }
