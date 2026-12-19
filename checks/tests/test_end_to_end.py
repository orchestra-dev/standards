from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from standards_testkit.fixes import assert_lines_name_the_fix
from std.collections import FrozenList, FrozenOrderedSet

from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from checks.plan.end_to_end import (
    E2E_RUNS,
    STARTS_OWN_PROGRAM,
    EndToEnd,
    EndToEndSuite,
    load,
    started,
    within,
)
from checks.runtime.schemas import decode_checks

SUITE: Final = PurePosixPath("tests/test_cli.py")
FILES: Final = FrozenOrderedSet[str]((SUITE.as_posix(), "tests/test_rules.py"))


def loaded(text: str) -> EndToEnd:
    found = load(decode_checks(text), files=FILES)
    assert_lines_name_the_fix(found.problems)
    return found


def run(
    path: PurePosixPath,
    *,
    line: int,
    rule: str = STARTS_OWN_PROGRAM,
) -> Match:
    return Match(
        path=path,
        line=line,
        column=4,
        rule=rule,
        message="this test starts the whole program",
        item=UNNAMED,
    )


def runs(count: int, *, path: PurePosixPath = SUITE) -> Iterator[Match]:
    return (run(path, line=line) for line in range(1, count + 1))


SUITES: Final = FrozenList((EndToEndSuite(path=SUITE),))


def test_a_suite_names_one_test_file_of_the_project() -> None:
    found = loaded(f'[[e2e]]\npath = "{SUITE}"\n')
    assert found == EndToEnd(suites=SUITES, problems=FrozenList())


BROKEN: Final = (
    '[[e2e]]\npath = "tests/test_gone.py"\n',
    '[[e2e]]\npath = "../tests/test_cli.py"\n',
    "[[e2e]]\n",
    f'[[e2e]]\npath = "{SUITE}"\nruns = 9\n',
)


def test_a_suite_without_a_file_or_with_an_unknown_key_names_the_fix() -> None:
    found = loaded("\n".join(BROKEN))
    assert found.suites == ()
    gone, outside, empty, unknown = found.problems
    assert gone.startswith("checks.toml: e2e 1 names no test file")
    assert outside.startswith("checks.toml: e2e 2 names no test file")
    assert empty.startswith("checks.toml: e2e 3 names no test file")
    assert unknown.startswith("checks.toml: e2e 4 has unknown keys: runs")


def test_a_project_without_checks_toml_declares_no_suite() -> None:
    assert loaded("") == EndToEnd(suites=FrozenList(), problems=FrozenList())


def test_a_part_sees_the_suites_in_its_folder_from_its_own_root() -> None:
    found = EndToEnd(
        suites=FrozenList((
            EndToEndSuite(path=PurePosixPath("packages/web/tests/test_cli.py")),
            EndToEndSuite(path=PurePosixPath("tests/test_root.py")),
        )),
        problems=FrozenList(),
    )
    assert FrozenList(within(found, prefix="packages/web/")) == SUITES


def test_a_suite_starts_the_program_up_to_the_cap() -> None:
    assert started(FrozenList(runs(E2E_RUNS)), suites=SUITES) == ()


def test_a_suite_past_the_cap_is_reported_once_naming_it() -> None:
    (found,) = started(FrozenList(runs(E2E_RUNS + 1)), suites=SUITES)
    assert found.line == E2E_RUNS + 1
    assert f"{E2E_RUNS + 1} times" in found.message
    assert f"cap of {E2E_RUNS}" in found.message


def test_runs_outside_a_suite_and_other_rules_are_kept() -> None:
    other = run(SUITE, line=3, rule="assert-meaningful")
    outside = FrozenList(runs(1, path=PurePosixPath("tests/test_rules.py")))
    assert started(FrozenList((*outside, other)), suites=SUITES) == (
        *outside,
        other,
    )
