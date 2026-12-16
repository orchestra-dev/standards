from typing import Final

import pytest
from checks.base.catalog import validate
from checks.base.exceptions import Issue, RuleId, RuleKey
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.catalog import PYTHON_RULES

CATALOGS: Final = FrozenOrderedDict.of({"python": PYTHON_RULES})


def test_python_rules_validate_against_their_definitions() -> None:
    rules = (
        "for-range-len",
        "no-such-rule",
        "STR001",
        "STR002:Class.method",
        "STR009",
        "mutation",
    )
    exceptions = load("".join(entry("src/a.py", rule=rule) for rule in rules))
    defined = (RuleKey(rule_id=RuleId("for-range-len")),)
    issues = validate(
        PYTHON_RULES,
        exceptions=exceptions,
        files=FrozenList(("src/a.py",)),
        attributes=(),
        defined=defined,
    )
    assert issues == (
        Issue(
            location="exceptions.toml (src/a.py, no-such-rule)",
            message="unknown rule for python; fix: name a rule the python checks print, or remove the entry",
        ),
        Issue(
            location="exceptions.toml (src/a.py, STR009)",
            message="unknown rule for python; fix: name a rule the python checks print, or remove the entry",
        ),
        Issue(
            location="exceptions.toml (src/a.py, mutation)",
            message="unknown rule for python; fix: name a rule the python checks print, or remove the entry",
        ),
    )


def test_names_on_a_rule_whose_findings_carry_no_item_are_refused() -> None:
    exceptions = load(
        entry("src/a.py", rule="E501")
        + 'names = ["f"]\n'
        + entry("src/a.py", rule="for-range-len")
        + 'names = ["f"]\n'
        + entry("src/a.py", rule="unused")
        + 'names = ["f"]\n',
    )
    issues = validate(
        PYTHON_RULES,
        exceptions=exceptions,
        files=FrozenList(("src/a.py",)),
        attributes=(),
        defined=(RuleKey(rule_id=RuleId("for-range-len")),),
    )
    assert issues == (
        Issue(
            location="exceptions.toml (src/a.py, E501)",
            message=(
                "names items, but only ast-grep rules and `unused` name the"
                " item of a finding; fix: remove `names`"
            ),
        ),
    )


def test_an_entry_without_names_may_cover_several_manifests() -> None:
    exceptions = load(entry("*/package.json", rule="unused"))
    files = FrozenList(("a/package.json", "b/package.json"))
    assert not validate(
        PYTHON_RULES,
        exceptions=exceptions,
        files=files,
        attributes=(),
    )


@pytest.mark.parametrize(
    ("language", "rule", "expected"),
    FrozenList((
        ("python", "flaky", ""),
        ("python", "std", "rules"),
        ("python", "drift:tool.ruff", "drift"),
        ("python", "IMM005", "immutability"),
        ("python", "IMM02", "ruff"),
        ("python", "PUR001", "purity"),
        ("python", "PUR001:attrs.x", "purity"),
        ("python", "PUR001:", ""),
        ("python", "unused", "unused"),
        ("python", "for-range-len", "rules"),
        ("python", "STR001", "structure"),
        ("python", "STR002", "structure"),
        ("python", "STR002:Class.method", "structure"),
        ("python", "STR002:", ""),
        ("python", "STR01", ""),
        ("python", "", ""),
        ("python", "bogus.rule", ""),
        ("python", "rules", "rules"),
        ("python", "STR002:C..method", ""),
        ("python", "simplify-boolean-expression", "rules"),
        ("python", "E501", "ruff"),
        ("python", "purity:lodash", ""),
        ("python", "workflows/shellcheck/SC2086", "workflows"),
        ("python", "workflows/Expression", ""),
    )),
)
def test_kind(language: str, rule: str, expected: str) -> None:
    found = CATALOGS.get(language)
    assert found is not None
    assert found.kind(rule) == expected
