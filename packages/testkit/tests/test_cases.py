import re
from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.catalog import CORE, Family, Rule, catalog
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Finding, Outcome
from standards_testkit.cases import example_files, ran
from standards_testkit.catalogued import (
    Case,
    Found,
    Ran,
    fixture_files,
    gaps,
    misnamed,
    own,
    uncovered,
)
from standards_testkit.fakes import Spy
from standards_testkit.recorded import overlaid
from standards_testkit.worktrees import repository, tracked, write
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from tests.web_fixtures import web_fixture

SHELL: Final = Rule(kind="shell", statement="Shell functions stay simple.")
STRUCTURE: Final = Family(
    kind="structure",
    statement="A function stays small.",
    pattern=re.compile(r"STR\d"),
)
OTHER: Final = Family(
    kind="ruff",
    statement="Code passes ruff.",
    pattern=re.compile(r".*"),
)
RULES: Final = catalog("python", entries=(SHELL, STRUCTURE, OTHER))
FAILING: Final = Case(
    rule="shell",
    check="shell",
    findings=FrozenList((
        Found(rule="shell", path=PurePosixPath("a.py"), line=1),
    )),
)
PASSING: Final = Case(rule="shell", check="shell")


def test_a_case_with_findings_is_named_failing_and_expects_them() -> None:
    assert FAILING.name == "shell-fails"
    assert FAILING.expected == Ran(
        statuses=FrozenList(("failed",)),
        findings=FAILING.findings,
    )


def test_a_case_without_findings_is_named_passing_and_expects_none() -> None:
    assert PASSING.name == "shell-passes"
    assert PASSING.expected == Ran(statuses=FrozenList(("passed",)))
    assert PASSING.files == EMPTY_MAPPING


def test_a_catalogs_own_entries_leave_out_the_cores() -> None:
    assert CORE
    assert FrozenList(own(RULES)) == (SHELL, STRUCTURE, OTHER)


def test_an_entry_with_both_cases_is_covered() -> None:
    assert (
        FrozenList(
            uncovered(
                RULES, entries=(SHELL,), cases=FrozenList((FAILING, PASSING))
            )
        )
        == ()
    )


def test_an_entry_is_named_for_each_case_it_lacks() -> None:
    assert FrozenList(
        uncovered(
            RULES, entries=(SHELL, STRUCTURE), cases=FrozenList((FAILING,))
        )
    ) == (
        "`shell` has no passing case",
        "`structure` has no failing case",
        "`structure` has no passing case",
    )
    assert FrozenList(
        uncovered(RULES, entries=(SHELL,), cases=FrozenList((PASSING,)))
    ) == ("`shell` has no failing case",)


def test_a_case_counts_for_the_first_entry_that_accepts_its_rule() -> None:
    cases = (
        Case(
            rule="STR1",
            check="structure",
            findings=FrozenList((Found(rule="STR1"),)),
        ),
        Case(rule="STR1", check="structure"),
    )
    assert FrozenList(
        uncovered(RULES, entries=(STRUCTURE, OTHER), cases=FrozenList(cases))
    ) == (
        "`ruff` has no failing case",
        "`ruff` has no passing case",
    )


def test_a_failing_case_expects_a_finding_of_its_own_rule() -> None:
    other = Case(
        rule="shell",
        check="shell",
        findings=FrozenList((Found(rule="F401"),)),
    )
    both = Case(
        rule="shell",
        check="shell",
        findings=FrozenList((Found(rule="F401"), Found(rule="shell"))),
    )
    assert FrozenList(misnamed((FAILING, PASSING, other, both))) == (
        "`shell-fails` expects no finding of `shell`",
    )


def test_the_gaps_are_the_uncovered_entries_then_the_misnamed_cases() -> None:
    other = Case(
        rule="shell",
        check="shell",
        findings=FrozenList((Found(rule="F401"),)),
    )
    assert FrozenList(
        gaps(RULES, entries=(SHELL,), cases=FrozenList((other,)))
    ) == (
        "`shell` has no passing case",
        "`shell-fails` expects no finding of `shell`",
    )


@pytest.fixture
def example(tmp_path: Path) -> Path:
    work = repository(tmp_path)
    write(
        work,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "[project]\n",
            "src/a.py": "A = 1\n",
        }),
    )
    tracked(work)
    write(work, files=FrozenOrderedDict.of({"untracked.py": "B = 2\n"}))
    return work


def test_an_example_in_a_folder_of_its_repository_lists_its_own_files(
    example: Path,
) -> None:
    write(
        example,
        files=FrozenOrderedDict.of({
            "inner/tool.py": "C = 3\n",
            "inner/sub/b.py": "D = 4\n",
        }),
    )
    tracked(example)

    assert example_files(example / "inner") == FrozenOrderedDict.of({
        "tool.py": "C = 3\n",
        "sub/b.py": "D = 4\n",
    })


def test_a_folder_outside_a_repository_has_no_example_files(
    tmp_path: Path,
) -> None:
    assert example_files(tmp_path) == EMPTY_MAPPING


def test_a_tracked_tree_inside_git_metadata_uses_its_own_example_files(
    example: Path,
) -> None:
    tree = example / ".git/librarian/tree/tree"
    write(
        tree,
        files=FrozenOrderedDict.of({
            "inner/knip.json": "{}",
            "inner/src/module.ts": web_fixture(
                "test_cases/a-tracked-tree-inside-git-metadata-uses-its-own-example-files-module.ts"
            ),
            "inner/node_modules/tmp": "local",
        }),
    )
    assert example_files(tree / "inner") == FrozenOrderedDict.of({
        "knip.json": "{}",
        "src/module.ts": web_fixture(
            "test_cases/a-tracked-tree-inside-git-metadata-uses-its-own-example-files-module.ts"
        ),
    })
    assert "untracked.py" not in example_files(example)


def test_running_a_case_judges_its_project_and_keeps_its_findings() -> None:
    project = FrozenOrderedDict.of({"src/a.py": "A = 1\n"})
    seen = Spy[tuple[Case, OrderedMapping[str, str]]]()

    def judge(case: Case, given: OrderedMapping[str, str]) -> Outcome:
        seen.record((case, given))
        return Outcome(
            status=1,
            findings=FrozenList((
                Finding(
                    rule="shell",
                    message="too many decisions",
                    path=PurePosixPath("src/a.py"),
                    line=1,
                ),
                Finding(rule="shell", message="too large a share"),
            )),
        )

    found = ran(FAILING, project=project, judge=judge)

    assert seen.seen() == ((FAILING, project),)
    assert found == Ran(
        statuses=FrozenList(("failed",)),
        findings=FrozenList((
            Found(rule="shell", path=PurePosixPath("src/a.py"), line=1),
            Found(rule="shell"),
        )),
    )


def test_a_case_whose_judge_passes_has_passed() -> None:
    def pass_case(_case: Case, _given: OrderedMapping[str, str]) -> Outcome:
        return Outcome()

    found = ran(
        PASSING,
        project=FrozenOrderedDict[str, str](),
        judge=pass_case,
    )

    assert found == Ran(statuses=FrozenList(("passed",)))


def test_a_case_removes_its_removed_files_from_the_baseline() -> None:
    case = Case(
        rule="shell",
        check="shell",
        files=FrozenOrderedDict(
            fixture_files(FrozenOrderedDict.of({"b.py": "B = 2\n"}))
        ),
        removed=FrozenList(("a.py",)),
    )

    baseline = FrozenOrderedDict.of({"a.py": "A = 1\n", "c.py": "C = 3\n"})

    assert overlaid(
        baseline,
        files=case.sources(),
        removed=case.removed,
    ) == FrozenOrderedDict.of({"c.py": "C = 3\n", "b.py": "B = 2\n"})
