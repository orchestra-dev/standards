from standards_testkit.catalogued import own, uncovered
from std.collections import FrozenList

from standards_rust.rules.catalog import RUST_RULES
from tests.cases import CASES


def test_every_rule_has_a_failing_and_a_passing_case() -> None:
    assert (
        FrozenList(uncovered(RUST_RULES, entries=own(RUST_RULES), cases=CASES))
        == ()
    )
