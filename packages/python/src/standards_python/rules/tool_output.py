from decimal import Decimal
from functools import partial
from math import ceil
from pathlib import PurePath, PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.values import Finding, Outcome, relative
from librarian.core.verification import ScopeName
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import grouped
from std.record import record
lazy from checks.base.markup import XmlElement

FAILURES: Final = FrozenOrderedSet("failure", "error")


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
        path=found.path,
        line=found.line,
    )


def finding_line(finding: Finding) -> str:
    return f"{finding.path}:{finding.line}: {finding.rule} {finding.message}"


def reported(found: OrderedSequence[Finding], *, status: int) -> Outcome:
    return Outcome(
        lines=FrozenList.of(map(finding_line, found)),
        status=status,
        findings=FrozenList.of(found),
    )


def lint_outcome(
    found: OrderedSequence[Finding],
    *,
    status: int,
    stale: Outcome,
) -> Outcome:
    return Outcome(
        lines=FrozenList(*map(finding_line, found), *stale.lines),
        status=max(status, stale.status),
        findings=FrozenList(*found, *stale.findings),
    )


def junit_cases(element: XmlElement) -> FrozenList[XmlElement]:
    return FrozenList(
        *((element,) if element.tag == "testcase" else ()),
        *(case for child in element.children for case in junit_cases(child)),
    )


def reported_path(file: str, *, root: PurePath) -> PurePosixPath:
    path = relative(file, cwd=root.as_posix())
    return PurePosixPath(path)


def case_scope(case: XmlElement, *, root: PurePath) -> ScopeName | None:
    file = case.attribute("file")
    name, _, _ = case.attribute("name").partition("[")
    if not file or not name:
        return None
    path = reported_path(file, root=root)
    module = ".".join(path.with_suffix("").parts)
    owner = case.attribute("classname")
    if owner and owner != module and not owner.startswith(f"{module}."):
        return None
    classes = owner.removeprefix(module).strip(".").replace(".", "::")
    return ScopeName("::".join(filter(None, (path.as_posix(), classes, name))))


def case_seconds(case: XmlElement) -> Decimal | None:
    raw = case.attribute("time")
    whole, point, fraction = raw.partition(".")
    if not whole.isdecimal() or (point and not fraction.isdecimal()):
        return None
    return Decimal(raw)


def group_seconds(cases: OrderedSequence[XmlElement]) -> int | None:
    seconds = FrozenList.of(
        elapsed for case in cases if (elapsed := case_seconds(case)) is not None
    )
    return ceil(sum(seconds)) if len(seconds) == len(cases) else None


def case_durations(
    root: PurePath,
    *,
    report: XmlElement,
) -> Iterator[tuple[ScopeName, int]]:
    by_scope = junit_cases(report) ^ grouped(by=partial(case_scope, root=root))
    return (
        (scope, seconds)
        for scope, cases in by_scope.items()
        if scope is not None
        if (seconds := group_seconds(cases)) is not None
    )


def failed_case(
    root: PurePath,
    *,
    case: XmlElement,
    outcome: XmlElement,
) -> Finding:
    found = case.attributes
    test = "::".join(filter(None, (found.get("classname"), found.get("name"))))
    line = found.get("line")
    return Finding(
        rule=f"pytest:{outcome.tag}",
        message=f"{test}: {outcome.attributes.get('message', '')}",
        path=reported_path(file, root=root)
        if (file := found.get("file"))
        else None,
        line=int(line) + 1 if line and line.isdigit() else None,
    )


def failures(root: PurePath, *, report: XmlElement) -> Iterator[Finding]:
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
    return FrozenOrderedSet.of(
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
