from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList
from std.record import amend, record, to

from checks.base import values
from checks.base.exceptions import (
    EXCEPTIONS,
    Count,
    ExceptionEntry,
    ExceptionKey,
    Issue,
)
from checks.base.items import listed
from checks.base.values import Outcome, summarized
lazy from checks.base.items import FindingItem

STALE: Final = "stale-exception"


@final
@record
class Finding:
    path: PurePosixPath
    rule: ExceptionKey
    item: FindingItem


def unmatched(
    entry: ExceptionEntry,
    *,
    found: Iterable[Finding],
) -> Iterator[str]:
    covered = FrozenList.of(
        finding
        for finding in found
        if entry.covers(finding.rule, path=finding.path, item=finding.item)
    )
    if entry.names:
        yield from (
            f"names `{name}`, which matches no finding; fix: remove the name"
            for name in entry.names
            if not any(
                listed(finding.item, names=(name,)) for finding in covered
            )
        )
    elif not covered:
        yield "matches no finding; fix: remove the entry"
    if entry.count is not None and covered:
        yield from miscounted(entry.count, found=len(covered))


def miscounted(count: Count, *, found: int) -> Iterator[str]:
    if found > count:
        yield (
            f"has `count = {count}`, but the rule finds {found} here,"
            f" {found - count} over; fix: change the code until it finds"
            f" {count}"
        )
    elif found < count:
        yield (
            f"has `count = {count}`, but the rule finds {found} here; fix:"
            f" write `count = {found}`"
        )


def stale_exceptions(
    entries: Iterable[ExceptionEntry],
    *,
    found: Iterable[Finding] = (),
    unchecked: Iterable[PurePosixPath] = (),
    rule: str | None = None,
) -> Iterator[Issue]:
    findings = FrozenList.of(found)
    skipped = FrozenList.of(unchecked)
    return (
        Issue(
            location=f"{EXCEPTIONS} ({written(entry)})",
            message=message,
            entry=written(entry),
        )
        for entry in entries
        if rule in {None, entry.rule}
        and not any(entry.path.matches(path) for path in skipped)
        for message in unmatched(entry, found=findings)
    )


def written(entry: ExceptionEntry) -> str:
    return f"{entry.path}, {entry.rule}"


def stale_finding(issue: Issue) -> values.Finding:
    return values.Finding(
        rule=STALE,
        message=f"({issue.entry}) {issue.message}",
        path=EXCEPTIONS,
    )


def issue_line(issue: Issue) -> str:
    return f"{issue.location}: {issue.message}"


def shown(finding: values.Finding) -> str:
    if finding.path is None:
        return finding.message
    if finding.line is None:
        return f"{finding.path}: {finding.message}"
    return f"{finding.path}:{finding.line}: {finding.message}"


def reported(
    found: Iterable[values.Finding],
    *,
    stale: Iterable[Issue] = (),
    passing: str = "All checks passed",
) -> Outcome:
    findings = FrozenList.of(found)
    issues = FrozenList.of(stale)
    outcome = summarized(
        FrozenList(*map(shown, findings), *map(issue_line, issues)),
        passing=passing,
    )
    return amend(
        outcome,
        to(
            Outcome,
            findings=FrozenList(*findings, *map(stale_finding, issues)),
        ),
    )
