from pathlib import Path, PurePosixPath
from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Iterator

from checks.base.values import Finding, relative
from std.codec import as_type, json
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.result import Result
from std.schema import Malformed

from standards_python.rules.tool_output import RuffViolation

REPORTED: Final = FrozenOrderedSet(("error", "warning"))


class Location(TypedDict, extra_items=json.Value):
    row: int
    column: NotRequired[int]


class RuffFinding(TypedDict, extra_items=json.Value):
    code: str | None
    name: str | None
    message: str
    filename: str
    location: Location | None


class Position(TypedDict, extra_items=json.Value):
    line: int


class Span(TypedDict, extra_items=json.Value):
    start: Position


class Diagnostic(TypedDict, extra_items=json.Value):
    file: str
    severity: str
    message: str
    range: NotRequired[Span]
    rule: NotRequired[str]


class TypeReport(TypedDict, extra_items=json.Value):
    generalDiagnostics: FrozenList[Diagnostic]


def ruff_violation(root: Path, *, found: RuffFinding) -> RuffViolation:
    location = found.get("location")
    return RuffViolation(
        path=PurePosixPath(
            relative(found.get("filename"), cwd=root.as_posix())
        ),
        line=location.get("row") if location else None,
        column=location.get("column") if location else None,
        code=found.get("code"),
        name=found.get("name"),
        message=found.get("message"),
    )


def ruff_violations(
    report: str,
    *,
    root: Path,
) -> Result[FrozenList[RuffViolation], Malformed]:
    def violations(
        items: OrderedSequence[RuffFinding],
    ) -> Iterator[RuffViolation]:
        return (ruff_violation(root, found=item) for item in items)

    return (
        json.decode(report)
        >> as_type[FrozenList[RuffFinding]]
        >> violations
        >> FrozenList[RuffViolation]
    )


def ruff_scanned(listing: str, *, root: Path) -> Iterator[PurePosixPath]:
    return (
        PurePosixPath(relative(path, cwd=root.as_posix()))
        for path in listing.splitlines()
    )


def line_of(span: Span | None) -> int | None:
    if span is None:
        return None
    start = span.get("start")
    return start.get("line") + 1


def diagnosed(root: Path, *, found: Diagnostic) -> Finding:
    return Finding(
        rule=found.get("rule") or "types",
        message=found.get("message"),
        path=PurePosixPath(relative(found.get("file"), cwd=root.as_posix())),
        line=line_of(found.get("range")),
    )


def type_findings(
    report: str,
    *,
    root: Path,
) -> Result[FrozenList[Finding], Malformed]:
    def findings(decoded: TypeReport) -> Iterator[Finding]:
        return (
            diagnosed(root, found=item)
            for item in decoded.get("generalDiagnostics")
            if item.get("severity") in REPORTED
        )

    return (
        json.decode(report)
        >> as_type[TypeReport]
        >> findings
        >> FrozenList[Finding]
    )
