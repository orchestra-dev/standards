import pytest
from checks.base.values import Outcome
from checks.rules.repository.policy import Policy
from standards_testkit.cases import ran
from standards_testkit.helpers import posix_paths
from std.collections import FrozenList, OrderedMapping
lazy from standards_testkit.catalogued import Case

from standards_rust.rules.drift import RUST
from tests.cases import POLICY_CASES
from tests.policies import policy_run


def policed(_: Case, project: OrderedMapping[str, str]) -> Outcome:
    asked = Policy(
        configuration=RUST,
        standards="/std",
        files=posix_paths(project),
    )
    return policy_run(asked, project)


@pytest.mark.parametrize(
    "case",
    POLICY_CASES,
    ids=FrozenList.of(case.name for case in POLICY_CASES),
)
def test_policy_finds_what_the_case_expects(case: Case) -> None:
    found = ran(case, project=case.sources(), judge=policed)
    assert found == case.expected
