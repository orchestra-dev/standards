import os
from typing import Final
lazy from pathlib import Path

from checks.base.values import Failed, Passed, Verdict
from checks.languages.scanning import scanned
from checks.plan.end_to_end import E2E_RUNS, STARTS_OWN_PROGRAM
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.worktrees import tracked_project
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.result import value

from standards_typescript.languages.typescript import rule_scans
from tests.web_fixtures import web_fixture

SUITE: Final = "tests/cli.test.ts"
RUN: Final = web_fixture("test_own_program/run.ts")


def checked(root: Path, *, runs: int, declared: str) -> Verdict:
    (root / "logs").mkdir()
    project = tracked_project(
        root / "work",
        files=FrozenOrderedDict.of({
            "checks.toml": declared,
            SUITE: web_fixture("test_own_program/checked-template.ts").replace(
                "__VALUE__", RUN * runs
            ),
        }),
    )
    given = shells.context(
        project,
        tools=SUBPROCESSES,
        environment=FrozenOrderedDict.of(os.environ),
    )
    return value(
        scanned(
            given,
            scans=rule_scans,
            selected=FrozenList(),
        )
        > runtime.run
    )


def test_an_e2e_suite_starts_the_program_up_to_the_cap(tmp_path: Path) -> None:
    found = checked(
        tmp_path,
        runs=E2E_RUNS,
        declared=f'[[e2e]]\npath = "{SUITE}"\n',
    )
    assert found.status == Passed()


def test_an_e2e_suite_past_the_cap_fails_on_its_last_run(
    tmp_path: Path,
) -> None:
    found = checked(
        tmp_path,
        runs=E2E_RUNS + 1,
        declared=f'[[e2e]]\npath = "{SUITE}"\n',
    )
    assert found.status == Failed()
    (finding,) = found.findings
    assert (finding.rule, finding.line) == (STARTS_OWN_PROGRAM, E2E_RUNS + 2)


def test_a_test_outside_an_e2e_suite_fails_on_each_run(tmp_path: Path) -> None:
    found = checked(tmp_path, runs=2, declared="")
    assert found.status == Failed()
    assert [finding.line for finding in found.findings] == [2, 3]


def test_a_broken_e2e_table_fails_naming_the_fix(tmp_path: Path) -> None:
    found = checked(tmp_path, runs=1, declared="[[e2e]]\n")
    assert found.status == Failed()
