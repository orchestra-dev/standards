from typing import Final

from standards_rust.rules.catalog import RUST_RULES
from standards_rust.rules.sources import rust_source
from standards_rust.rules.syntax import assertion_issues, type_issues
from std.collections import FrozenList, FrozenOrderedDict

from tests.texts import clippy_config

BANS: Final = clippy_config(
    'disallowed-types = [{ path = "serde_json::Value", reason = "fix: use a declared type" }]',
).disallowed_types


def test_disallowed_type_imports_and_qualified_constructors() -> None:
    source = rust_source(
        """\
use {serde_json::{Value as Dynamic, json}};
fn packet() {
    let _ = Dynamic::Null;
    let _ = ::serde_json /* codec */ ::r#Value::Null;
    let _ = local::Value::Null;
    let _ = "serde_json::Value::Null";
}
""",
    )
    files = FrozenOrderedDict.of({"src/lib.rs": source})
    issues = FrozenList.of(
        type_issues(files, bans=BANS),
    )
    assert FrozenList.of(issue.location for issue in issues) == (
        "src/lib.rs:1",
        "src/lib.rs:4",
    )
    first, _ = issues
    assert first.message == (
        "[record-format] uses a disallowed type `serde_json::Value`; fix: use a declared type"
    )


def test_every_record_format_crate_is_checked_and_others_are_not() -> None:
    bans = clippy_config(
        'disallowed-types = ["toml::Value", "ciborium::Value", "rmpv::Value", "std::rc::Rc"]',
    ).disallowed_types
    source = rust_source(
        """\
fn f() {
    let _ = toml::Value::Integer(1);
    let _ = ciborium::Value::Null;
    let _ = rmpv::Value::Nil;
    let _ = std::rc::Rc::new(1);
}
""",
    )
    files = FrozenOrderedDict.of({"src/lib.rs": source})
    issues = FrozenList.of(
        type_issues(files, bans=bans),
    )
    assert FrozenList.of(
        (issue.location, issue.message) for issue in issues
    ) == FrozenList.of(
        (
            f"src/lib.rs:{line}",
            f"[record-format] uses a disallowed type `{path}`; fix: choose an allowed type",
        )
        for line, path in (
            (2, "toml::Value"),
            (3, "ciborium::Value"),
            (4, "rmpv::Value"),
        )
    )


def test_importing_a_member_of_a_disallowed_type_is_caught() -> None:
    source = rust_source("use serde_json::{Value::Null};\n")
    files = FrozenOrderedDict.of({"src/lib.rs": source})
    issues = FrozenList.of(
        type_issues(files, bans=BANS),
    )
    assert FrozenList.of(issue.location for issue in issues) == (
        "src/lib.rs:1",
    )


def test_only_rust_files_are_checked() -> None:
    source = rust_source("use serde_json::Value;\n")
    files = FrozenOrderedDict.of({"src/lib.txt": source})
    assert not FrozenList.of(
        type_issues(files, bans=BANS),
    )


def test_an_assert_over_an_inequality_fails_naming_assert_ne() -> None:
    source = rust_source(
        """\
fn f() {
    assert!(total != 3);
    debug_assert!(f(a, b) != limit);
    std::assert!(&left != &right);
    proptest! { fn g(x: u8) { assert!(x != 0); } }
}
""",
    )
    files = FrozenOrderedDict.of({"src/lib.rs": source})
    issues = FrozenList.of(
        assertion_issues(files),
    )
    assert FrozenList.of((issue.location, issue.rule) for issue in issues) == (
        ("src/lib.rs:2", "assert-comparison"),
        ("src/lib.rs:3", "assert-comparison"),
        ("src/lib.rs:4", "assert-comparison"),
        ("src/lib.rs:5", "assert-comparison"),
    )
    first, second, *_ = issues
    assert first.message == (
        "[assert-comparison] `assert!(a != b)` reports only that it failed;"
        " use `assert_ne!(a, b)`, which shows both values"
    )
    assert "`debug_assert_ne!(a, b)`" in second.message


def test_an_assert_that_shows_its_values_or_tests_more_passes() -> None:
    source = rust_source(
        """\
fn f() {
    assert_ne!(total, 3);
    assert!(ready);
    assert!(left != right && ready);
    assert!(left != right || ready);
    assert!(items.iter().all(|item| item != 0));
    assert!(!(left != right));
    assert!(ready, "left != right");
    assert!(left != right, "secret");
    const { assert!(1 != 2); }
    assert!(ready, "{}", left != right);
    core::panic!(left != right);
    other!(left != right);
    let _ = left != right;
}
""",
    )
    files = FrozenOrderedDict.of({"src/lib.rs": source})
    assert not FrozenList.of(
        assertion_issues(files),
    )


def test_assertions_are_checked_only_in_rust_files() -> None:
    source = rust_source("fn f() { assert!(left != right); }")
    files = FrozenOrderedDict.of({"README.md": source})
    assert not FrozenList.of(
        assertion_issues(files),
    )


def test_an_exception_may_name_assert_comparison() -> None:
    assert RUST_RULES.kind("assert-comparison") == "assert-comparison"
    assert RUST_RULES.exceptable("assert-comparison")
