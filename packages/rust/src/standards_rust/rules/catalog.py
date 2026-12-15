import re
from typing import Final

from checks.base.ast_grep import Match
from checks.base.catalog import RULE_FAMILY, Family, Rule, catalog
from checks.base.exceptions import FLAKY
from checks.base.globs import declared_globs
from checks.base.sides import Files
from std.collections import FrozenOrderedSet

from standards_rust.rules.syntax import ASSERT_COMPARISON

API: Final = "api"
BOX: Final = "box"
UNUSED_PUBLIC: Final = "unused-public"
RUST_CODE: Final = Files(
    files=declared_globs(("**/*.rs",)),
    tests=declared_globs(("**/tests.rs", "**/*_tests.rs")),
)


COMPARISON_MACROS: Final = FrozenOrderedSet((
    "assert_eq",
    "assert_ne",
    "std::assert_eq",
    "std::assert_ne",
    "core::assert_eq",
    "core::assert_ne",
))


def allowed_macro(match: Match) -> bool:
    return (
        match.rule == "construct-macro"
        and match.macro in COMPARISON_MACROS
        and RUST_CODE.side(str(match.path)) == "tests"
    )


RUST_LINT: Final = re.compile(r"(?:clippy::)?[a-z_]+")
PUBLIC_ITEM: Final = re.compile(
    rf"{UNUSED_PUBLIC}:[A-Za-z0-9_]+(?:::[A-Za-z0-9_]+)?",
)

RUST_RULES: Final = catalog(
    "rust",
    entries=(
        Rule(
            kind=API,
            statement="A core library's public API takes and returns only data.",
        ),
        Rule(kind=FLAKY, statement="A test passes on its first run."),
        Rule(
            kind=BOX,
            statement="A core library holds no `Box`, `Rc` or `Arc`.",
        ),
        Rule(
            kind=ASSERT_COMPARISON,
            statement="An inequality assertion is `assert_ne!`, which shows both values.",
        ),
        Family(
            kind=UNUSED_PUBLIC,
            statement=(
                "A library's public item is used outside its crate by code"
                " other than tests."
            ),
            pattern=PUBLIC_ITEM,
        ),
        Family(
            kind="attribute",
            statement="An `#[expect]` of a rustc or clippy lint carries an exception.",
            pattern=RUST_LINT,
        ),
        RULE_FAMILY,
    ),
)
