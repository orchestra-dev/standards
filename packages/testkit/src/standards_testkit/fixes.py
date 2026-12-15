import re
from typing import Final
lazy from collections.abc import Iterable

lazy from checks.base.exceptions import Issue
lazy from checks.base.values import Outcome

FIX: Final = "; fix: "
ESCAPE: Final = re.compile(r"exception")
ALTERNATIVE: Final = re.compile(r"\bor\b")


def assert_names_the_fix(message: str) -> None:
    wrong, separator, change = message.partition(FIX)
    escape = ESCAPE.search(change)
    named = (
        wrong.strip()
        and separator
        and change.strip()
        and "exceptions.toml" not in wrong
        and (escape is None or ALTERNATIVE.search(change[: escape.start()]))
    )
    if not named:
        raise AssertionError(message)


def assert_each_names_the_fix(issues: Iterable[Issue]) -> None:
    for issue in issues:
        assert_names_the_fix(issue.message)


def assert_lines_name_the_fix(found: Iterable[str]) -> None:
    for line in found:
        assert_names_the_fix(line)


def assert_findings_name_the_fix(outcome: Outcome) -> None:
    assert_lines_name_the_fix(outcome.lines[:-1] if outcome.status else ())
