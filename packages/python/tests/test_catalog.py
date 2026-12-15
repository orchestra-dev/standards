from typing import Final

import pytest
from checks.base.catalog import supported_kind
from checks.base.exceptions import RuleId, RuleKey
from std.collections import FrozenList

from standards_python.rules.catalog import PYTHON_RULES, python_rule_is_known

RULES: Final = (RuleKey(rule_id=RuleId("bare-except")),)


@pytest.mark.parametrize(
    ("rule", "expected"),
    FrozenList((
        ("STR001", True),
        ("STR002:Reader.read", True),
        ("STR003", False),
        ("bare-except", True),
        ("print-call", False),
        ("E501", True),
    )),
)
def test_a_python_rule_is_known_by_its_code_or_its_rule_rule(
    rule: str,
    *,
    expected: bool,
) -> None:
    assert python_rule_is_known(rule, defined=RULES) is expected


@pytest.mark.parametrize(
    ("rule", "expected"),
    FrozenList((
        ("STR001", "structure"),
        ("STR003", ""),
        ("bare-except", "rules"),
        ("no-collections-module", "rules"),
        ("print-call", ""),
        ("IMM005", "immutability"),
        ("PUR003:os.environ", "purity"),
        ("E501", "ruff"),
    )),
)
def test_the_python_rules_name_the_kind_of_each_known_rule(
    rule: str,
    expected: str,
) -> None:
    assert supported_kind(PYTHON_RULES, rule=rule, defined=RULES) == expected
