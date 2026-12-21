from pathlib import Path

import pytest
from std.collections import FrozenList

from standards_rust.cli import inventory_request


def test_inventory_accepts_a_job_cap_and_deduplicates_selected_rules() -> None:
    plain = inventory_request(FrozenList(("app", "output")))
    assert plain.jobs is None
    assert not plain.selected
    assert plain.project == Path("app")
    assert plain.output == Path("output")
    checking = inventory_request(
        FrozenList((
            "app",
            "output",
            "--jobs",
            "3",
            "--check",
            "bool-storage",
            "--check",
            "numeric-choice",
            "--check",
            "bool-storage",
        ))
    )
    assert checking.jobs == 3
    assert FrozenList(checking.selected) == ("bool-storage", "numeric-choice")


@pytest.mark.parametrize(
    "option",
    FrozenList((
        "--jobs 0",
        "--jobs -1",
        "--jobs x",
        "--check missing",
        "--check",
    )),
)
def test_invalid_inventory_requests_fail_before_building(option: str) -> None:
    arguments = FrozenList(("app", "output", *option.split()))
    with pytest.raises(SystemExit) as stopped:
        _ = inventory_request(arguments)
    assert stopped.value.code == 2
