from typing import Final

import pytest
from checks.base.catalog import supported_kind
from std.collections import FrozenList, FrozenOrderedDict

from standards_typescript.rules.catalog import TYPESCRIPT_RULES

CATALOGS: Final = FrozenOrderedDict.of({"typescript": TYPESCRIPT_RULES})


def test_a_known_rule_is_exceptable_and_an_unknown_one_is_not() -> None:
    assert TYPESCRIPT_RULES.exceptable("lint/eslint/no-bitwise")
    assert not supported_kind(TYPESCRIPT_RULES, rule="no-such-rule", defined=())


@pytest.mark.parametrize(
    ("language", "rule", "expected"),
    FrozenList((
        ("typescript", "flaky", ""),
        ("typescript", "unused", "unused"),
        ("typescript", "lint/typescript/no-floating-promises", "oxlint"),
        ("typescript", "lint/eslint/no-bitwise", "oxlint"),
        ("typescript", "lint/@nkzw/no-instanceof", "oxlint"),
        ("typescript", "lint/@scope/plugin/a-rule", "oxlint"),
        ("typescript", "lint/@/no-instanceof", ""),
        ("typescript", "lint/no-bitwise", ""),
        ("typescript", "typescript/no-floating-promises", ""),
        ("typescript", "purity:lodash", "purity"),
        ("typescript", "purity:@effect/platform-node/NodeRuntime", "purity"),
        ("typescript", "purity:", ""),
        ("typescript", "schema-any", "rules"),
        ("typescript", "workflows/shellcheck", "workflows"),
    )),
)
def test_kind(language: str, rule: str, expected: str) -> None:
    found = CATALOGS.get(language)
    assert found is not None
    assert found.kind(rule) == expected
