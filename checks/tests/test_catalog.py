from checks.base.catalog import CORE, catalog, supported_kind
from checks.base.exceptions import MARKDOWN, MODE, RuleKey
lazy from checks.base.collections import Membership


def test_a_catalog_keeps_its_language_and_the_core_rules() -> None:
    rules = catalog("go", entries=())
    assert rules.language == "go"
    assert rules.entries == CORE


def test_a_catalog_knows_every_rule_its_entries_accept_by_default() -> None:
    assert (
        supported_kind(catalog("go", entries=()), rule=MODE, defined=()) == MODE
    )


def all_but_mode(rule: str, **_: Membership[RuleKey]) -> bool:
    return rule != MODE


def test_a_package_can_refuse_a_rule_its_entries_accept() -> None:
    rules = catalog("go", entries=(), known=all_but_mode)
    assert not supported_kind(rules, rule=MODE, defined=())


def test_the_markdown_rule_says_skills_are_allowed() -> None:
    assert any(
        "skill" in entry.statement for entry in CORE if entry.accepts(MARKDOWN)
    )
