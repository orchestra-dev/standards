import pytest
from std.collections import FrozenList

from standards_typescript.rules.catalog import TYPESCRIPT_RULES, oxlint_rule


@pytest.mark.parametrize(
    ("rule", "expected"),
    FrozenList((
        ("lint/eslint/no-bitwise", "eslint/no-bitwise"),
        ("lint/@scope/plugin/a-rule", "@scope/plugin/a-rule"),
        ("lint/no-bitwise", ""),
        ("purity:lodash", ""),
    )),
)
def test_an_oxlint_exception_names_its_plugin_and_rule(
    rule: str,
    expected: str,
) -> None:
    assert oxlint_rule(rule) == expected


def test_the_typescript_rules_follow_the_core_rules() -> None:
    assert TYPESCRIPT_RULES.kind("comment") == "comment"
    assert TYPESCRIPT_RULES.kind("purity:lodash") == "purity"
    assert not TYPESCRIPT_RULES.kind("flaky")
