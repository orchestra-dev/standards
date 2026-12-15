import pytest
from standards_testkit.cases import ran
from std.collections import FrozenList, FrozenOrderedDict
lazy from standards_testkit.catalogued import Case

from tests.cases import CASES
from tests.judges import judged


@pytest.mark.parametrize(
    "case",
    CASES,
    ids=FrozenList(case.name for case in CASES),
)
def test_the_rule_finds_what_the_case_expects(case: Case) -> None:
    found = ran(case, project=FrozenOrderedDict.of(case.files), judge=judged)
    assert found == case.expected
