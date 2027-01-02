import pytest
from standards_testkit.cases import ran
from std.collections import FrozenList
lazy from standards_testkit.catalogued import Case

from tests.cases import COMPILER_CASES
from tests.compiler import compiled


@pytest.mark.parametrize(
    "case",
    COMPILER_CASES,
    ids=FrozenList.of(case.name for case in COMPILER_CASES),
)
def test_compiler_finds_what_the_case_expects(case: Case) -> None:
    found = ran(case, project=case.sources(), judge=compiled)
    assert found == case.expected
