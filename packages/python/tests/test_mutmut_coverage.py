lazy from pathlib import Path

import pytest

from standards_python.languages.mutmut_coverage_runner import (
    ExternalCoverageError,
    ordered_tests,
    read_coverage,
    selector,
)


def test_direct_candidates_run_before_recorded_and_incidental_candidates() -> (
    None
):
    incidental = "tests/test_demo.py::test_uses_helper"
    direct = "tests/test_demo.py::test_calls_function"
    recorded = "tests/test_demo.py::test_covers_function"
    assert ordered_tests(
        (incidental, recorded, direct),
        ranking={incidental: 2, recorded: 1, direct: 0},
    ) == [
        direct,
        recorded,
        incidental,
    ]


def test_parametrized_id_keeps_class_and_test_name() -> None:
    assert selector("tests/test_demo.py::TestPolicy::test_value[a::b]") == (
        "tests/test_demo.py::TestPolicy::test_value"
    )


def test_a_stale_selection_cannot_leave_a_mutant_uncovered(
    tmp_path: Path,
) -> None:
    document = tmp_path / "coverage.json"
    _ = document.write_text(
        '{"version": 1, "tests": {"demo.x_result__mutmut_1": []}}',
        encoding="utf-8",
    )
    with pytest.raises(
        ExternalCoverageError, match="name every selected mutant"
    ):
        _ = read_coverage(
            document,
            mutant_names=("demo.x_result__mutmut_1", "demo.x_result__mutmut_2"),
        )
