import pytest
from standards_testkit.cases import ran
from std.collections import FrozenList
lazy from standards_testkit.catalogued import Case

from tests.cases import TOOL_CASES
from tests.judges import judged


@pytest.mark.parametrize(
    "case",
    TOOL_CASES,
    ids=FrozenList.of(case.name for case in TOOL_CASES),
)
def test_the_rule_finds_what_the_case_expects(case: Case) -> None:
    found = ran(case, project=case.sources(), judge=judged)
    assert found == case.expected
