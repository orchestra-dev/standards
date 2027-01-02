from pathlib import PurePosixPath

from standards_testkit.helpers import dotted, entry, load
from std.collections import FrozenList

from checks.base import values
from checks.base.items import UNNAMED
from checks.base.stale import Finding, reported, stale_exceptions


def test_an_unchecked_path_leaves_its_matching_exceptions_undecided() -> None:
    exceptions = load(
        entry("src/**", rule="STR001") + entry("src/a.py", rule="STR001"),
    )
    issues = stale_exceptions(
        exceptions.entries,
        found=(),
        unchecked=(PurePosixPath("src/b.py"),),
    )
    assert FrozenList.of(issue.location for issue in issues) == (
        "exceptions.toml (src/a.py, STR001)",
    )


def test_a_rule_judges_only_the_exceptions_it_owns() -> None:
    exceptions = load(
        entry("b.py", rule="api")
        + entry("a.py", rule="api")
        + entry("c.py", rule="box"),
    )
    found = (Finding(path=PurePosixPath("a.py"), rule="api", item=UNNAMED),)
    issues = stale_exceptions(exceptions.entries, found=found, rule="api")
    assert FrozenList.of(issue.entry for issue in issues) == ("b.py, api",)


def test_each_overlapping_exception_can_cover_the_same_finding() -> None:
    exceptions = load(
        entry("src/**", rule="STR001") + entry("src/a.py", rule="STR001:f"),
    )
    assert not FrozenList.of(
        stale_exceptions(
            exceptions.entries,
            found=(
                Finding(
                    path=PurePosixPath("src/a.py"),
                    rule="STR001:f",
                    item=UNNAMED,
                ),
            ),
        )
    )


def test_each_unused_name_needs_its_own_finding() -> None:
    exceptions = load(entry("a.py", rule="unused") + 'names = ["one", "two"]\n')
    issues = FrozenList.of(
        stale_exceptions(
            exceptions.entries,
            found=(
                Finding(
                    path=PurePosixPath("a.py"),
                    rule="unused",
                    item=dotted("two"),
                ),
            ),
        )
    )
    assert len(issues) == 1
    assert "`one`" in next(iter(issues)).message


def test_a_rule_reports_the_same_findings_as_lines_and_records() -> None:
    exceptions = load(entry("src/b.ts", rule="api"))
    stale = stale_exceptions(exceptions.entries, found=())
    found = (
        values.Finding(
            rule="api",
            message="exports too much",
            path=PurePosixPath("src/a.ts"),
            line=12,
        ),
        values.Finding(
            rule="api",
            message="has no entry",
            path=PurePosixPath("src/c.ts"),
        ),
        values.Finding(rule="api", message="nowhere"),
    )
    outcome = reported(found, stale=stale)
    assert outcome.lines == (
        "src/a.ts:12: exports too much",
        "src/c.ts: has no entry",
        "nowhere",
        "exceptions.toml (src/b.ts, api): matches no finding; fix: remove the entry",
        "Found 4 issues",
    )
    assert outcome.status == 1
    assert outcome.findings == (
        *found,
        values.Finding(
            rule="stale-exception",
            message="(src/b.ts, api) matches no finding; fix: remove the entry",
            path=PurePosixPath("exceptions.toml"),
        ),
    )


def test_a_rule_without_findings_passes_with_its_summary() -> None:
    outcome = reported((), passing="no shell")
    assert outcome.lines == ("no shell",)
    assert outcome.status == 0
    assert not outcome.findings


def test_a_rule_without_findings_passes_by_default() -> None:
    assert reported(()).lines == ("All checks passed",)
