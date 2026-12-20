import pytest
from standards_testkit.helpers import entry, excepted, load, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok
from std.schema import Malformed

from standards_rust.languages.payloads import (
    decode_manifest,
    decode_nextest_config,
)
from standards_rust.rules.config import (
    NO_LINTS,
    CargoLints,
    LintSetting,
    RetryDeclaration,
    cargo_lints,
    nextest_config,
    nextest_retries,
)
from tests.texts import proptest_cases


def lints(text: str) -> CargoLints:
    manifest = ok(decode_manifest(text))
    return cargo_lints(manifest)


def test_package_lints_win_unless_they_defer_to_the_workspace() -> None:
    workspace = '[workspace.lints.rust]\nunsafe_code = "forbid"\n'
    forbidden = CargoLints(
        rust=FrozenOrderedDict.of({"unsafe_code": LintSetting(level="forbid")}),
    )
    assert lints(f'[lints.rust]\ndead_code = "deny"\n{workspace}') == (
        CargoLints(
            rust=FrozenOrderedDict.of({"dead_code": LintSetting(level="deny")}),
        )
    )
    assert lints(f"[lints]\nworkspace = true\n{workspace}") == forbidden
    assert lints(workspace) == forbidden


def test_a_manifest_without_lints_has_none() -> None:
    assert lints('[package]\nname = "core"\n') == NO_LINTS
    assert lints("[lints]\nworkspace = true\n") == NO_LINTS


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("retries = 2\n", RetryDeclaration.PRESENT),
        ("[profile.ci]\nretries = 1\n", RetryDeclaration.PRESENT),
        ("[[profile.ci.overrides]]\nretries = 1\n", RetryDeclaration.PRESENT),
        ('[profile.ci]\nslow-timeout = "60s"\n', RetryDeclaration.ABSENT),
        (
            '[[profile.ci.overrides]]\nfilter = "all()"\n',
            RetryDeclaration.ABSENT,
        ),
        ("", RetryDeclaration.ABSENT),
    )),
)
def test_nextest_retries_anywhere_in_the_config(
    text: str,
    *,
    expected: RetryDeclaration,
) -> None:
    config = ok(decode_nextest_config(text))
    assert nextest_retries(config) is (expected is RetryDeclaration.PRESENT)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("[env]\nPROPTEST_CASES = 0\n", 0),
        ('[env]\nPROPTEST_CASES = "0"\n', 0),
        ("[env]\nPROPTEST_CASES = { value = 64 }\n", 64),
        ("[env]\nOTHER = 1\n", None),
        (None, None),
    )),
)
def test_proptest_cases_accept_any_non_negative_count(
    text: str | None,
    expected: int | None,
) -> None:
    assert proptest_cases(text) == Ok(expected)


@pytest.mark.parametrize("value", FrozenList(("-1", '"-1"', '"many"')))
def test_proptest_cases_reject_anything_else(value: str) -> None:
    found = proptest_cases(f"[env]\nPROPTEST_CASES = {value}\n")
    assert found == Err(
        Malformed(message="env.PROPTEST_CASES must be a non-negative integer"),
    )


def test_nextest_config_retries_each_flaky_test_once() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("provider_refresh_*", rule="flaky")
        + entry("src/a.rs", rule="api")
        + entry("tests::slow", rule="flaky"),
    })
    junit = '[profile.default.junit]\npath = "t.xml"\n'
    assert nextest_config(excepted(texts), junit="t.xml") == (
        "[[profile.default.overrides]]\n"
        'filter = "test(#provider_refresh_*)"\n'
        "retries = 1\n"
        "[[profile.default.overrides]]\n"
        'filter = "test(#tests::slow)"\n'
        f"retries = 1\n{junit}"
    )
    assert nextest_config(load(None), junit="t.xml") == junit
