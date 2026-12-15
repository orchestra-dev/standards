from standards_testkit.catalogued import own, uncovered
from std.collections import FrozenList

from standards_typescript.rules.catalog import TYPESCRIPT_RULES
from tests.cases import CASES


def test_every_rule_has_a_failing_and_a_passing_case() -> None:
    assert (
        FrozenList(
            uncovered(
                TYPESCRIPT_RULES, entries=own(TYPESCRIPT_RULES), cases=CASES
            )
        )
        == ()
    )
