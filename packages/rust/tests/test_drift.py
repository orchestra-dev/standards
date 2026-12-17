from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.exceptions import Issue
from standards_testkit.drift import Drift, issues
from standards_testkit.fixes import assert_each_names_the_fix
from standards_testkit.helpers import ok
from standards_testkit.snapshots import Snapshots
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.result import Err, Ok

from standards_rust.rules.drift import rust_drift, rust_sources, rust_wanted
from standards_rust.rules.sources import rust_source
from tests.texts import DECODERS, proptest_cases

snapshot: Final = Snapshots(decoders=DECODERS, want=rust_wanted)
EMPTY_MAPPING: Final = FrozenOrderedDict[str, str]()


STANDARD_CARGO: Final = """
[lints.rust]
unsafe_code = "deny"
warnings = "forbid"
[lints.clippy]
all = { level = "deny", priority = -1 }
"""
STANDARD_CLIPPY: Final = """
disallowed-types = [{ path = "core::cell::Cell", reason = "x" }, { path = "a::B" }]
disallowed-methods = [{ path = "a::f" }]
"""
RUST_STANDARDS: Final = FrozenOrderedDict.of({
    "packages/rust/config/Cargo.fragment.toml": STANDARD_CARGO,
    "packages/rust/config/clippy.toml": STANDARD_CLIPPY,
})


def test_rust_project_matching_the_standard_has_no_drift() -> None:
    project = FrozenOrderedDict.of({
        "Cargo.toml": STANDARD_CARGO,
        "clippy.toml": STANDARD_CLIPPY,
        ".cargo/config.toml": '[env]\nPROPTEST_CASES = "16"\n',
    })
    assert ok(rust_drift(snapshot(project, RUST_STANDARDS))) == ()


def test_rust_project_without_config_has_no_drift() -> None:
    assert ok(rust_drift(snapshot(EMPTY_MAPPING, RUST_STANDARDS))) == ()


def test_rust_project_that_weakens_every_check() -> None:
    project = FrozenOrderedDict.of({
        "Cargo.toml": """
[workspace.lints.rust]
unsafe_code = "warn"
warnings = "deny"
unused = "allow"
missing_docs = "deny"
[workspace.lints.clippy]
all = "deny"
pedantic = { level = "warn" }
""",
        ".clippy.toml": 'disallowed-types = [{ path = "a::B" }]\n',
        ".cargo/mutants.toml": 'exclude_globs = ["x"]\nexclude_re = ["y"]\nexamine_globs = ["z"]\nexamine_re = ["w"]\n',
        ".cargo/config.toml": '[env]\nPROPTEST_CASES = { value = "15" }\n',
    })
    found = ok(rust_drift(snapshot(project, RUST_STANDARDS)))
    assert found == issues(
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.rust.unsafe_code",
            "lints.rust.unsafe_code is weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.rust.warnings",
            "lints.rust.warnings is weaker than `forbid`; fix: set it to `forbid`",
        ),
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.rust.unused",
            "lints.rust.unused relaxes a lint; fix: remove it",
        ),
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.clippy.pedantic",
            "lints.clippy.pedantic relaxes a lint; fix: remove it",
        ),
        Drift(
            PurePosixPath("clippy.toml"),
            "disallowed-types:core::cell::Cell",
            "disallowed-types lacks `core::cell::Cell`; fix: add `core::cell::Cell` to disallowed-types",
        ),
        Drift(
            PurePosixPath("clippy.toml"),
            "disallowed-methods:a::f",
            "disallowed-methods lacks `a::f`; fix: add `a::f` to disallowed-methods",
        ),
        Drift(
            PurePosixPath(".cargo/mutants.toml"),
            "mutants.exclude_globs",
            "mutants.exclude_globs hides code from checks; fix: remove mutants.exclude_globs",
        ),
        Drift(
            PurePosixPath(".cargo/mutants.toml"),
            "mutants.exclude_re",
            "mutants.exclude_re hides code from checks; fix: remove mutants.exclude_re",
        ),
        Drift(
            PurePosixPath(".cargo/mutants.toml"),
            "mutants.examine_globs",
            "mutants.examine_globs hides code from checks; fix: remove mutants.examine_globs",
        ),
        Drift(
            PurePosixPath(".cargo/mutants.toml"),
            "mutants.examine_re",
            "mutants.examine_re hides code from checks; fix: remove mutants.examine_re",
        ),
        Drift(
            PurePosixPath(".cargo/config.toml"),
            "env.PROPTEST_CASES",
            "PROPTEST_CASES is below 16; fix: set it to at least 16",
        ),
    )


@pytest.mark.parametrize(
    "config",
    FrozenList((
        "[profile.default]\nretries = 2\n",
        '[[profile.ci.overrides]]\nfilter = "test(a)"\nretries = 1\n',
    )),
)
def test_rust_nextest_retries_are_drift(config: str) -> None:
    found = ok(
        rust_drift(
            snapshot(
                FrozenOrderedDict.of({".config/nextest.toml": config}),
                RUST_STANDARDS,
            ),
        ),
    )
    assert found == (
        Issue(
            location=".config/nextest.toml",
            message=(
                "retries hide failing tests; fix: remove them and make each test"
                " deterministic, or, if one can't be, a `flaky` exception naming"
                " it with its reason"
            ),
            rule="drift:nextest.retries",
        ),
    )
    assert_each_names_the_fix(found)


def test_rust_nextest_config_without_retries_has_no_drift() -> None:
    config = (
        '[profile.default]\nslow-timeout = "60s"\n'
        '[[profile.default.overrides]]\nfilter = "test(a)"\nthreads-required = 2\n'
    )
    project = FrozenOrderedDict.of({".config/nextest.toml": config})
    assert ok(rust_drift(snapshot(project, RUST_STANDARDS))) == ()


def test_rust_prefers_package_lints_and_clippy_toml() -> None:
    project = FrozenOrderedDict.of({
        "Cargo.toml": '[lints.rust]\nunsafe_code = "deny"\nwarnings = "forbid"\n[lints.clippy]\nall = "forbid"\n[workspace.lints.rust]\nunsafe_code = "allow"\n',
        "clippy.toml": STANDARD_CLIPPY,
        ".clippy.toml": "",
    })
    assert ok(rust_drift(snapshot(project, RUST_STANDARDS))) == ()


@pytest.mark.parametrize(
    ("config", "expected"),
    FrozenList((
        ('[env]\nPROPTEST_CASES = "8"\n', 8),
        ("[env]\nPROPTEST_CASES = 8\n", 8),
        ('[env]\nPROPTEST_CASES = { value = "9" }\n', 9),
        ("", None),
    )),
)
def test_proptest_cases(config: str, expected: int | None) -> None:
    assert proptest_cases(config) == Ok(expected)


@pytest.mark.parametrize("value", FrozenList(('"many"', "-1")))
def test_an_uncounted_proptest_setting_is_refused_as_drift(value: str) -> None:
    project = FrozenOrderedDict.of({
        ".cargo/config.toml": f"[env]\nPROPTEST_CASES = {value}\n",
    })
    assert ok(rust_drift(snapshot(project, RUST_STANDARDS))) == (
        Issue(
            location=".cargo/config.toml",
            message=(
                "env.PROPTEST_CASES must be a non-negative integer; fix: set"
                " it to a whole number of at least 16"
            ),
        ),
    )


def test_a_proptest_cases_flag_is_malformed_drift_input() -> None:
    project = FrozenOrderedDict.of({
        ".cargo/config.toml": "[env]\nPROPTEST_CASES = true\n",
    })
    found = rust_drift(snapshot(project, RUST_STANDARDS))
    assert isinstance(found, Err)
    assert "env.PROPTEST_CASES" in found.error.message
    assert "expected a valid integer" in found.error.message


def test_rust_lint_missing_from_the_project() -> None:
    standards = RUST_STANDARDS | FrozenOrderedDict.of({
        "packages/rust/config/Cargo.fragment.toml": '[lints.rust]\nunsafe_code = "warn"\n',
    })
    project = FrozenOrderedDict.of({
        "Cargo.toml": '[lints.rust]\nother = "deny"\nwild = "warn"\n',
    })
    assert ok(rust_drift(snapshot(project, standards))) == issues(
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.rust.unsafe_code",
            "lints.rust.unsafe_code is weaker than `warn`; fix: set it to `warn`",
        ),
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.rust.wild",
            "lints.rust.wild relaxes a lint; fix: remove it",
        ),
    )


def test_rust_clippy_toml_is_checked() -> None:
    project = FrozenOrderedDict.of({
        "clippy.toml": 'disallowed-methods = [{ path = "a::f" }]\n',
    })
    assert ok(rust_drift(snapshot(project, RUST_STANDARDS))) == issues(
        Drift(
            PurePosixPath("clippy.toml"),
            "disallowed-types:core::cell::Cell",
            "disallowed-types lacks `core::cell::Cell`; fix: add `core::cell::Cell` to disallowed-types",
        ),
        Drift(
            PurePosixPath("clippy.toml"),
            "disallowed-types:a::B",
            "disallowed-types lacks `a::B`; fix: add `a::B` to disallowed-types",
        ),
    )


DOC_LINTS_ALLOWED: Final = """
[lints.clippy]
pedantic = { level = "deny", priority = -1 }
missing_errors_doc = "allow"
missing_panics_doc = "allow"
"""
DOC_LINT_STANDARDS: Final = RUST_STANDARDS | FrozenOrderedDict.of({
    "packages/rust/config/Cargo.fragment.toml": DOC_LINTS_ALLOWED,
})


@pytest.mark.parametrize(
    "setting",
    FrozenList((
        "",
        'missing_errors_doc = "deny"',
        'missing_errors_doc = { level = "warn" }',
        'missing_errors_doc = { level = "allow", priority = -2 }',
    )),
)
def test_rust_lint_the_standard_allows_is_drift_when_stricter(
    setting: str,
) -> None:
    project = FrozenOrderedDict.of({
        "Cargo.toml": DOC_LINTS_ALLOWED.replace(
            'missing_errors_doc = "allow"',
            setting,
        ),
    })
    assert ok(rust_drift(snapshot(project, DOC_LINT_STANDARDS))) == issues(
        Drift(
            PurePosixPath("Cargo.toml"),
            "lints.clippy.missing_errors_doc",
            "lints.clippy.missing_errors_doc is stricter than the standard's `allow`; fix: set it to `allow`, at a priority no lower than any stricter entry",
        ),
    )


def test_rust_project_allowing_the_doc_lints_has_no_drift() -> None:
    project = FrozenOrderedDict.of({"Cargo.toml": DOC_LINTS_ALLOWED})
    assert ok(rust_drift(snapshot(project, DOC_LINT_STANDARDS))) == ()


@pytest.mark.parametrize(
    ("lints", "drifted"),
    FrozenList((
        (
            (
                'pedantic = { level = "deny", priority = 1 }\n'
                'missing_errors_doc = "allow"\nmissing_panics_doc = "allow"\n'
            ),
            (
                "lints.clippy.missing_errors_doc",
                "lints.clippy.missing_panics_doc",
            ),
        ),
        (
            (
                'pedantic = { level = "deny", priority = -1 }\n'
                'missing_errors_doc = "allow"\n'
                'missing_panics_doc = { level = "allow", priority = 1 }\n'
            ),
            (),
        ),
    )),
)
def test_an_allowed_lint_is_overridden_only_by_a_stricter_later_entry(
    lints: str,
    drifted: OrderedSequence[str],
) -> None:
    project = FrozenOrderedDict.of({"Cargo.toml": f"[lints.clippy]\n{lints}"})
    found = ok(rust_drift(snapshot(project, DOC_LINT_STANDARDS)))
    assert FrozenList(issue.rule.removeprefix("drift:") for issue in found) == (
        drifted
    )


def test_a_rust_project_without_the_standard_s_files_has_no_drift() -> None:
    project = FrozenOrderedDict.of({
        "Cargo.toml": '[lints.rust]\nunsafe_code = "deny"\n',
        "clippy.toml": 'disallowed-methods = [{ path = "a::f" }]\n',
    })
    assert ok(rust_drift(snapshot(project, EMPTY_MAPPING))) == ()


def test_a_clippy_toml_lacking_a_standard_macro_is_drift() -> None:
    standards = RUST_STANDARDS | FrozenOrderedDict.of({
        "packages/rust/config/clippy.toml": 'disallowed-macros = [{ path = "std::dbg" }]\n',
    })
    project = FrozenOrderedDict.of({"clippy.toml": ""})
    assert ok(rust_drift(snapshot(project, standards))) == issues(
        Drift(
            PurePosixPath("clippy.toml"),
            "disallowed-macros:std::dbg",
            "disallowed-macros lacks `std::dbg`; fix: add `std::dbg` to disallowed-macros",
        ),
    )


def test_a_project_without_the_standard_s_clippy_toml_bans_no_type() -> None:
    parsed = FrozenOrderedDict.of({
        "src/lib.rs": rust_source("use serde_json::Value;\n"),
    })
    assert (
        FrozenList(
            rust_sources(snapshot(EMPTY_MAPPING, EMPTY_MAPPING), parsed=parsed),
        )
        == ()
    )


@pytest.mark.parametrize(
    "key",
    FrozenList((
        "PROPTEST_CASES",
        "PROPTEST_RNG_SEED",
        "PROPTEST_RNG_ALGORITHM",
        "PROPTEST_DISABLE_FAILURE_PERSISTENCE",
    )),
)
@pytest.mark.parametrize(
    "file",
    FrozenList((
        PurePosixPath(".cargo/config.toml"),
        PurePosixPath(".cargo/config"),
    )),
)
def test_cargo_cannot_force_a_shared_proptest_setting(
    key: str, file: PurePosixPath
) -> None:
    project = FrozenOrderedDict.of({
        file.as_posix(): f'[env]\n{key} = {{ value = "31", force = true }}\n',
    })
    assert ok(rust_drift(snapshot(project, RUST_STANDARDS))) == issues(
        Drift(
            file,
            f"env.{key}.force",
            "Cargo overrides the shared proptest profile; fix: remove force = true",
        ),
    )
