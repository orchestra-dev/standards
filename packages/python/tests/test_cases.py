from standards_python.rules.catalog import PYTHON_RULES
from standards_testkit.catalogued import gaps
from std.collections import FrozenList

from tests.cases import CASES


def test_every_rule_has_a_failing_and_a_passing_case() -> None:
    assert (
        FrozenList.of(
            gaps(PYTHON_RULES, entries=PYTHON_RULES.entries, cases=CASES)
        )
        == ()
    )
