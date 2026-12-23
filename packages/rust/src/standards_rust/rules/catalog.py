import re
from typing import Final

from checks.base.ast_grep import Match
from checks.base.catalog import RULE_FAMILY, Family, Rule, catalog
from checks.base.exceptions import FLAKY
from std.collections import FrozenOrderedSet

from standards_rust.rules.determinism import (
    NONDETERMINISTIC_INPUT,
    PROFILE_OVERRIDE,
)
from standards_rust.rules.serde import BOOL_CODEC
from standards_rust.rules.serde_labels import WIRE_ENUM
from standards_rust.rules.sources import RUST_CODE
from standards_rust.rules.syntax import ASSERT_COMPARISON

API: Final = "api"
BOX: Final = "box"
UNUSED_PUBLIC: Final = "unused-public"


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
        and RUST_CODE.side(match.path) == "tests"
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
        Rule(
            kind="bool-storage", statement="Retained choices use a named type."
        ),
        Rule(
            kind="discarded-result-error",
            statement="Report an error before returning a value.",
        ),
        Rule(
            kind="tuple-arguments",
            statement="A signature takes at most four inputs including the receiver and all anonymous tuple elements. External trait signatures are exempt.",
        ),
        Rule(
            kind="numeric-choice",
            statement="Data fields retain the named cases of a choice.",
        ),
        Rule(
            kind="bounded-truncation",
            statement="Checked collections reject excess input unless the caller explicitly requests truncation.",
        ),
        Rule(
            kind="threshold-order",
            statement="First-match integer thresholds increase strictly for upper bounds and decrease strictly for lower bounds.",
        ),
        Rule(
            kind="constant-fallback",
            statement="Authored numeric constants satisfy domain constraints during constant evaluation.",
        ),
        Rule(
            kind="exhaustive-traversal",
            statement="A complete traversal visits every member of a closed set exactly once.",
        ),
        Rule(
            kind="explicit-mapping",
            statement="An explicit match or a dedicated table maps a quantity to a different concept.",
        ),
        Rule(
            kind="shared-payload",
            statement="Variants with the same payload and processing steps carry the distinction in a named mode.",
        ),
        Rule(
            kind="select-before-call",
            statement="A match selects the changing constant argument before a shared method call.",
        ),
        Rule(
            kind="core-host-capability",
            statement="The shell performs host operations.",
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
        Rule(
            kind=PROFILE_OVERRIDE,
            statement="The shared proptest profile sets the case count and seed.",
        ),
        Rule(
            kind=NONDETERMINISTIC_INPUT,
            statement="A test draws inputs from strategies, fixed data or controlled clocks.",
        ),
        Rule(
            kind=BOOL_CODEC,
            statement="A Serde codec carries a choice as named cases.",
        ),
        Rule(
            kind=WIRE_ENUM,
            statement="A derived wire enum defines the labels accepted by a closed Serde decoder.",
        ),
        RULE_FAMILY,
    ),
)
