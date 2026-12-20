from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.rules.repository.policy import Policy, paths
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import entry, lines, load, posix_paths
from std.collections import FrozenList, FrozenOrderedDict

from standards_rust.rules.drift import RUST
from standards_rust.rules.policy import INLINE_TESTS, WRAPPED_TESTS
from tests.policies import policy_run

STD: Final = "C:/standards"
NEEDS: Final = (
    "needs a path, a rule and a reason; fix: give it a non-empty `path`,"
    " `rule` and `reason`"
)
UNTRACKED: Final = (
    "path matches no tracked file; fix: point the path at a tracked file,"
    " or remove the entry"
)
STALE: Final = "matches no drift; fix: remove the entry"
UNKNOWN: Final = "unknown rule for rust; fix: name a rule the rust checks print, or remove the entry"


def test_policy_validates_rust_exceptions() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/lib.rs", rule="Bad-Rule")
        + entry("src/lib.rs", rule="Worse-Rule")
        + entry("src/lib.rs", rule="clippy::a")
        + entry("gone/**", rule="dead_code")
        + entry("profiles/**", rule="drift:lints.rust.x")
        + entry("src/lib.rs", rule="clippy::b"),
        "Cargo.toml": "",
        "src/lib.rs": '#[expect(clippy::a, reason = "x")]\nfn f() {}\n',
    })
    outcome = policy_run(
        Policy(
            configuration=RUST,
            standards=STD,
            files=posix_paths(("Cargo.toml", "src/lib.rs")),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml (src/lib.rs, Bad-Rule): {UNKNOWN}",
        f"exceptions.toml (src/lib.rs, Worse-Rule): {UNKNOWN}",
        f"exceptions.toml (gone/**, dead_code): {UNTRACKED}",
        (
            "exceptions.toml (src/lib.rs, clippy::b): no matching #[expect]"
            " attribute; fix: remove the entry"
        ),
        f"exceptions.toml (profiles/**, drift:lints.rust.x): {STALE}",
        "Found 5 issues",
    )


def test_policy_refuses_an_inline_rust_test_module_and_passes_tests_rs() -> (
    None
):
    source = (
        'const S: &str = "#[cfg(test)] mod t { }";\n'
        "#[cfg(test)]\n"
        "impl S {}\n"
        "#[cfg(test)]\n"
        '#[expect(clippy::a, reason = "x")]\n'
    )
    inline = f"{source}mod tests {{\n    #[test]\n    fn t() {{}}\n}}\n"
    moved = f"{source}mod tests;\n"
    tests = "#[test]\nfn t() {}\n"
    files = ("src/lib.rs", "src/tests.rs")
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/lib.rs", rule="clippy::a"),
    })
    refused = policy_run(
        Policy(configuration=RUST, standards=STD, files=posix_paths(files)),
        FrozenOrderedDict.of({
            **texts,
            "src/lib.rs": inline,
            "src/tests.rs": tests,
        }),
    )
    passed = policy_run(
        Policy(configuration=RUST, standards=STD, files=posix_paths(files)),
        FrozenOrderedDict.of({
            **texts,
            "src/lib.rs": moved,
            "src/tests.rs": tests,
        }),
    )
    assert lines(refused) == (f"src/lib.rs:6: {INLINE_TESTS}", "Found 1 issues")
    assert lines(passed) == ("All checks passed",)


def test_a_test_only_module_under_tests_is_told_to_drop_its_cfg() -> None:
    text = "#[cfg(test)]\nmod vectors {}\n"
    outcome = policy_run(
        Policy(
            configuration=RUST,
            standards=STD,
            files=posix_paths(("tests/a.rs",)),
        ),
        FrozenOrderedDict.of({"tests/a.rs": text}),
    )
    assert_names_the_fix(WRAPPED_TESTS)
    assert "#![cfg(test)]" in WRAPPED_TESTS
    assert "drop" in WRAPPED_TESTS
    assert lines(outcome) == (
        f"tests/a.rs:2: {WRAPPED_TESTS}",
        "Found 1 issues",
    )
    file_level = "#![cfg(test)]\n\n#[test]\nfn vectors() {}\n"
    passed = policy_run(
        Policy(
            configuration=RUST,
            standards=STD,
            files=posix_paths(("tests/a.rs",)),
        ),
        FrozenOrderedDict.of({"tests/a.rs": file_level}),
    )
    assert lines(passed) == ("All checks passed",)


def test_paths_name_the_definition_of_an_excepted_rule() -> None:
    excepted = load(entry("src/a.rs", rule="pub-field-private-struct"))
    policy = Policy(
        configuration=RUST,
        standards=STD,
        files=posix_paths(("src/a.rs",)),
    )
    *_, shared, core = paths(policy, exceptions=excepted)
    assert (shared, core) == (
        PurePosixPath(f"{STD}/config/rules/rules/pub-field-private-struct.yml"),
        PurePosixPath(
            f"{STD}/config/rules-core/rules/pub-field-private-struct.yml"
        ),
    )


def test_policy_validates_core_rules_against_their_definitions() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/lib.rs", rule="core-no-async")
        + entry("src/lib.rs", rule="core-no-such-rule"),
        "Cargo.toml": "",
        "src/lib.rs": "fn f() {}\n",
        f"{STD}/config/rules-core/rules/core-no-async.yml": (
            "id: core-no-async\nrule:\n  kind: x\n"
        ),
    })
    outcome = policy_run(
        Policy(
            configuration=RUST,
            standards=STD,
            files=posix_paths(("Cargo.toml", "src/lib.rs")),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml (src/lib.rs, core-no-such-rule): {UNKNOWN}",
        "Found 1 issues",
    )


def test_flaky_tests_are_named_not_tracked_paths() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("refresh_*", rule="flaky")
        + entry("x", rule="flaky", reason=" "),
        "Cargo.toml": "",
    })
    outcome = policy_run(
        Policy(
            configuration=RUST,
            standards=STD,
            files=posix_paths(("Cargo.toml",)),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml: exception 2 {NEEDS}",
        "Found 1 issues",
    )


@pytest.mark.parametrize("rule", FrozenList(("comment", "record-format")))
def test_clean_source_reports_its_stale_policy_exception(rule: str) -> None:
    outcome = policy_run(
        Policy(configuration=RUST, standards=STD, files=posix_paths(("a.rs",))),
        FrozenOrderedDict.of({
            "exceptions.toml": entry("a.rs", rule=rule),
            "a.rs": "fn f() {}",
        }),
    )
    assert outcome.lines == (
        f"exceptions.toml (a.rs, {rule}): matches no finding; fix: remove the entry",
        "Found 1 issues",
    )


def test_required_external_value_has_a_file_scoped_exception() -> None:
    source = "fn packet() { let _ = serde_json::Value::Null; }"
    result = policy_run(
        Policy(
            configuration=RUST,
            standards="/std",
            files=posix_paths(("vendor.rs", "internal.rs")),
        ),
        FrozenOrderedDict.of({
            "vendor.rs": source,
            "internal.rs": source,
            "exceptions.toml": entry("vendor.rs", rule="record-format"),
            "/std/config/clippy.toml": 'disallowed-types = [{ path = "serde_json::Value" }]',
        }),
    )
    assert result.status == 1
    diagnostic, summary = result.lines
    assert diagnostic.startswith("internal.rs:1:")
    assert summary == "Found 1 issues"


def test_the_policy_reports_an_assert_over_an_inequality() -> None:
    result = policy_run(
        Policy(
            configuration=RUST,
            standards="/std",
            files=posix_paths(("src/lib.rs",)),
        ),
        FrozenOrderedDict.of({
            "src/lib.rs": "fn f() { assert!(left != right); }",
            "/std/config/clippy.toml": "",
        }),
    )
    assert result.status == 1
    diagnostic, summary = result.lines
    assert diagnostic.startswith("src/lib.rs:1:")
    assert "[assert-comparison]" in diagnostic
    assert summary == "Found 1 issues"
