lazy from pathlib import Path

import pytest
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.mutmut_coverage_runner import (
    compatible_pytest_args,
    ordered_tests,
    read_coverage,
    read_dynamic,
    selector,
)


def test_dynamic_candidates_keep_indirect_callers_and_prioritize_direct_tests() -> (
    None
):
    incidental = "tests/test_demo.py::test_calls_via_callback"
    direct = "tests/test_demo.py::test_calls_function[a::b]"
    recorded = "tests/test_demo.py::test_covers_function"
    assert FrozenList(
        ordered_tests(
            (incidental, recorded, direct),
            ranking=FrozenOrderedDict({
                "tests/test_demo.py::test_calls_function": 0,
                recorded: 1,
            }),
        ),
    ) == FrozenList((direct, recorded, incidental))


def test_parametrized_id_keeps_class_and_test_name() -> None:
    assert selector("tests/test_demo.py::TestPolicy::test_value[a::b]") == (
        "tests/test_demo.py::TestPolicy::test_value"
    )


def test_a_stale_selection_cannot_leave_a_mutant_uncovered(
    tmp_path: Path,
) -> None:
    document = tmp_path / "coverage.json"
    _ = document.write_text(
        '{"version": 2, "tests": {"demo.x_result__mutmut_1": []}}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="name every selected mutant"):
        _ = read_coverage(
            document,
            mutant_names=("demo.x_result__mutmut_1", "demo.x_result__mutmut_2"),
        )


def test_incomplete_native_stats_cannot_prove_effective_coverage(
    tmp_path: Path,
) -> None:
    path = tmp_path / "native-cache.json"
    _ = path.write_text('{"version": 2, "tests": {}}', encoding="utf-8")
    assert read_dynamic(path) is None


def test_recorded_coverage_accepts_only_controlled_pytest_options() -> None:
    assert compatible_pytest_args(
        ("-p", "mutmut_killers", "--hypothesis-profile=mutation"),
    )
    assert compatible_pytest_args(("--hypothesis-profile", "mutation"))
    assert not compatible_pytest_args(
        (
            "-p",
            "mutmut_killers",
            "--hypothesis-profile=mutation",
            "--backend=stub",
        ),
    )
    assert not compatible_pytest_args(("-o", "pythonpath=alternate"))
