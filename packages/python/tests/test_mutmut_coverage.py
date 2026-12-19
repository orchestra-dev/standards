lazy from pathlib import Path

import pytest
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.mutmut_coverage_runner import (
    compatible_pytest_args,
    ordered_tests,
    profile_matches,
    read_coverage,
    read_dynamic,
    read_timings,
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
            ranking=FrozenOrderedDict.of({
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
        """{
            "version": 2,
            "tests": {"demo.x_result__mutmut_1": []},
            "native_cache": null,
            "recorded": null,
            "discover": false
        }""",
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


def test_request_rejects_nested_malformed_priorities(tmp_path: Path) -> None:
    path = tmp_path / "coverage.json"
    _ = path.write_text(
        """{
            "version": 2,
            "tests": {"one": 42},
            "native_cache": null,
            "recorded": null,
            "discover": false
        }""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Malformed external mutmut coverage"):
        _ = read_coverage(path, mutant_names=("one",))


@pytest.mark.parametrize(
    "payload",
    FrozenList((
        '{"version": 2, "tests": {"demo.x_f": 42}, "seconds": {}}',
        '{"version": 2, "tests": {"demo.x_f": ["test_f"]}, "seconds": {}}',
        '{"version": 2, "tests": {}, "seconds": {"test_f": true}}',
        '{"version": 2, "tests": {}, "seconds": {"test_f": NaN}}',
    )),
)
def test_dynamic_coverage_rediscovery_rejects_invalid_data(
    tmp_path: Path,
    payload: str,
) -> None:
    path = tmp_path / "native-cache.json"
    _ = path.write_text(payload, encoding="utf-8")
    assert read_dynamic(path) is None


def test_recorded_timings_require_every_selected_test(tmp_path: Path) -> None:
    path = tmp_path / "timings.json"
    _ = path.write_text('{"test_direct": 0.2}', encoding="utf-8")
    with pytest.raises(
        ValueError, match="Missing or invalid external mutmut coverage timings"
    ):
        _ = read_timings(path, tests=("test_direct", "test_callback"))


def test_non_string_profile_cannot_attest_to_default_profile(
    tmp_path: Path,
) -> None:
    path = tmp_path / "profile.json"
    _ = path.write_text('{"profile": null}', encoding="utf-8")
    assert not profile_matches(path, expected=None)
