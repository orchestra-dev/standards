from typing import Final

import pytest
from checks.base.catalog import validate
from checks.base.exceptions import Issue
from standards_testkit.fixes import assert_each_names_the_fix
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_rust.rules.catalog import RUST_RULES

CATALOGS: Final = FrozenOrderedDict.of({"rust": RUST_RULES})


def test_validate_names_the_fix_for_each_entry_that_applies_to_nothing() -> (
    None
):
    exceptions = load(
        entry("src/lib.rs", rule="Bad-Rule")
        + entry("gone/**", rule="dead_code")
        + entry("src/lib.rs", rule="clippy::b")
        + entry("src/lib.rs", rule="clippy::a"),
    )
    issues = validate(
        RUST_RULES,
        exceptions=exceptions,
        files=FrozenList(("src/lib.rs",)),
        attributes=FrozenOrderedSet((("src/lib.rs", "clippy::a"),)),
    )
    assert issues == (
        Issue(
            location="exceptions.toml (src/lib.rs, Bad-Rule)",
            message=(
                "unknown rule for rust; fix: name a rule the rust checks print,"
                " or remove the entry"
            ),
        ),
        Issue(
            location="exceptions.toml (gone/**, dead_code)",
            message=(
                "path matches no tracked file; fix: point the path at a tracked"
                " file, or remove the entry"
            ),
        ),
        Issue(
            location="exceptions.toml (src/lib.rs, clippy::b)",
            message="no matching #[expect] attribute; fix: remove the entry",
        ),
    )
    assert_each_names_the_fix(issues)


@pytest.mark.parametrize(
    ("language", "rule", "expected"),
    FrozenList((
        ("rust", "std", "attribute"),
        ("rust", "api", "api"),
        ("rust", "flaky", "flaky"),
        ("rust", "drift:x", "drift"),
        ("rust", "pub-field-private-struct", "rules"),
        ("rust", "clippy::shadow_reuse", "attribute"),
        ("rust", "dead_code", "attribute"),
        ("rust", "Dead-Code", ""),
        ("rust", "workflows/expression", "workflows"),
        ("rust", "workflows/shellcheck/2086", ""),
    )),
)
def test_kind(language: str, rule: str, expected: str) -> None:
    found = CATALOGS.get(language)
    assert found is not None
    assert found.kind(rule) == expected
