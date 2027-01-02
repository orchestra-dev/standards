from pathlib import Path

import pytest
from std.collections import FrozenList
from std.command import Argv
from std.program import Usage, parsed
from std.result import Err, Ok, raised

from standards_rust.cli import Inventory, Modules, known_rules


def test_inventory_accepts_a_job_cap_and_deduplicates_selected_rules() -> None:
    plain = raised(Argv("inventory", "app", "output") >> parsed(Inventory))
    assert plain.jobs is None
    assert not plain.check
    assert plain.project == Path("app")
    assert plain.output == Path("output")
    line = Argv(
        "inventory",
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
    )
    checking = raised(line >> parsed(Inventory))
    assert checking.jobs == 3
    selected = raised(known_rules(checking.check))
    assert FrozenList.of(selected) == ("bool-storage", "numeric-choice")


@pytest.mark.parametrize(
    "option", FrozenList("--jobs 0", "--jobs -1", "--jobs x", "--check")
)
def test_invalid_inventory_requests_fail_before_building(option: str) -> None:
    line = Argv("inventory", "app", "output", *option.split())
    refused = line >> parsed(Inventory)
    assert isinstance(refused, Err)
    assert isinstance(refused.error, Usage)


def test_an_unknown_rule_is_refused_with_the_known_ones() -> None:
    refused = known_rules(FrozenList("missing"))
    assert isinstance(refused, Err)
    assert refused.error.message.startswith("unknown resolved rule missing. ")


def test_modules_reports_flattenings_of_two_children_or_more() -> None:
    assert Argv("modules", "app") >> parsed(Modules) == Ok(
        Modules(project=Path("app"))
    )
    refused = Argv("modules", "app", "--min-children", "1") >> parsed(Modules)
    assert isinstance(refused, Err)
