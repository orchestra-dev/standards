from pathlib import Path, PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.values import Finding, Outcome, relative
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
lazy from checks.base.markup import XmlElement

FAILURES: Final = FrozenOrderedSet(("failure", "error"))


@final
@record
class RuffViolation:
    path: PurePosixPath
    line: int | None
    code: str | None
    name: str | None
    message: str
    column: int | None = None


def ruff_finding(found: RuffViolation) -> Finding:
    return Finding(
        rule=found.code or "invalid-syntax",
        message=found.message,
        path=PurePosixPath(found.path.as_posix()),
        line=found.line,
    )


def finding_line(finding: Finding) -> str:
    return f"{finding.path}:{finding.line}: {finding.rule} {finding.message}"


def reported(found: OrderedSequence[Finding], *, status: int) -> Outcome:
    return Outcome(
        lines=FrozenList(map(finding_line, found)),
        status=status,
        findings=FrozenList(found),
    )


def lint_outcome(
    found: OrderedSequence[Finding],
    *,
    status: int,
    stale: Outcome,
) -> Outcome:
    return Outcome(
        lines=FrozenList((*map(finding_line, found), *stale.lines)),
        status=max(status, stale.status),
        findings=FrozenList((*found, *stale.findings)),
    )


def junit_cases(element: XmlElement) -> FrozenList[XmlElement]:
    return FrozenList((
        *((element,) if element.tag == "testcase" else ()),
        *(case for child in element.children for case in junit_cases(child)),
    ))


def failed_case(
    root: Path, *, case: XmlElement, outcome: XmlElement
) -> Finding:
    found = case.attributes
    test = "::".join(filter(None, (found.get("classname"), found.get("name"))))
    line = found.get("line")
    return Finding(
        rule=f"pytest:{outcome.tag}",
        message=f"{test}: {outcome.attributes.get('message', '')}",
        path=PurePosixPath(relative(file, cwd=root.as_posix()))
        if (file := found.get("file"))
        else None,
        line=int(line) + 1 if line and line.isdigit() else None,
    )


def failures(root: Path, *, report: XmlElement) -> Iterator[Finding]:
    return (
        failed_case(root, case=case, outcome=outcome)
        for case in junit_cases(report)
        for outcome in case.children
        if outcome.tag in FAILURES
    )


def test_file(test: str) -> str:
    file, _, _ = test.partition("::")
    return file


def node_prefixes(node: str) -> Iterator[str]:
    base, _, _ = node.partition("[")
    parts = base.split("::")
    return ("::".join(parts[:end]) for end in range(1, len(parts) + 1))


def collected_ids(listed: str) -> OrderedSet[str]:
    return FrozenOrderedSet(
        prefix
        for line in listed.splitlines()
        if "::" in line
        for prefix in node_prefixes(line.strip())
    )


def uncollected_ids(
    selected: Iterable[str],
    *,
    listed: str,
) -> Iterator[str]:
    found = collected_ids(listed)
    return (test for test in selected if test not in found)
