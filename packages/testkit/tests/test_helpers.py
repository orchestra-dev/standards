from typing import Final

import pytest
from checks.base.exceptions import Issue
from checks.base.values import Outcome
from std.collections import FrozenList

from standards_testkit.fixes import (
    assert_each_names_the_fix,
    assert_findings_name_the_fix,
    assert_lines_name_the_fix,
    assert_names_the_fix,
)

RESHAPE: Final = (
    "fix: name, type or restructure the code so it needs none,"
    " or, if it explains what we can't reshape, a `comment` exception with"
    " its reason"
)


@pytest.mark.parametrize(
    "message",
    FrozenList((
        f"comment; {RESHAPE}",
        f"docstring; {RESHAPE}",
        "type comment; fix: use an annotation",
        (
            "triple-slash directive; fix: name it in"
            " `compilerOptions.types` in tsconfig.json"
        ),
        (
            "`# noqa` silences ruff; fix: change the code so ruff passes,"
            " or, if the rule can't apply, an exception in exceptions.toml"
        ),
    )),
)
def test_a_message_naming_the_fix_passes(message: str) -> None:
    assert_names_the_fix(message)


@pytest.mark.parametrize(
    "message",
    FrozenList((
        "suppression `# noqa`; add an entry to exceptions.toml instead",
        "tool.ruff.preview is off (exception rule `drift:tool.ruff.preview`)",
        "comment; fix: ",
        "; fix: remove it",
        "`#[expect(x)]` is not in exceptions.toml; fix: add it",
        "retries hide failing tests; fix: list each flaky test in exceptions.toml",
    )),
)
def test_a_message_naming_only_the_rule_or_its_escape_fails(
    message: str,
) -> None:
    with pytest.raises(AssertionError):
        assert_names_the_fix(message)


def test_the_fix_starts_at_the_first_separator() -> None:
    assert_names_the_fix(
        "flaky test; fix: make it deterministic or; fix: an exception",
    )


def test_a_message_without_the_fix_fails_with_the_message() -> None:
    message = "suppression `# noqa`"
    with pytest.raises(AssertionError) as raised:
        assert_names_the_fix(message)
    assert raised.value.args == (message,)


def test_each_issue_must_name_the_fix() -> None:
    assert_each_names_the_fix((
        Issue(location="a.py", message="comment; fix: remove it"),
    ))
    with pytest.raises(AssertionError):
        assert_each_names_the_fix((Issue(location="a.py", message="comment"),))


def test_each_line_must_name_the_fix() -> None:
    assert_lines_name_the_fix(("comment; fix: remove it",))
    with pytest.raises(AssertionError):
        assert_lines_name_the_fix(("comment",))


def test_a_passing_outcome_has_no_findings_to_check() -> None:
    assert_findings_name_the_fix(
        Outcome(lines=FrozenList(("skipped clippy", "All checks passed"))),
    )


def test_a_failing_outcome_checks_each_line_but_its_summary() -> None:
    assert_findings_name_the_fix(
        Outcome(
            lines=FrozenList(("comment; fix: remove it", "1 finding")),
            status=1,
        ),
    )
    with pytest.raises(AssertionError):
        assert_findings_name_the_fix(
            Outcome(
                lines=FrozenList((
                    "comment; fix: remove it",
                    "comment",
                    "2 findings",
                )),
                status=1,
            ),
        )
