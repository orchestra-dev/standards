from pathlib import PurePosixPath
from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Mapping

from checks.base.values import Finding, relative
from std.collections import FrozenList, FrozenOrderedSet
from std.decode import decoded_json, validated
from std.result import Err, Ok, Result
from std.schema import JsonValue, Malformed

from standards_python.rules.tool_output import RuffViolation, ruff_finding

REPORTED: Final = FrozenOrderedSet(("error", "warning"))
DIAGNOSTICS: Final = "generalDiagnostics"


class Location(TypedDict, extra_items=JsonValue):
    row: int
    column: NotRequired[int]


class RuffFinding(TypedDict, extra_items=JsonValue):
    code: str | None
    name: str | None
    message: str
    filename: str
    location: Location | None


class Position(TypedDict, extra_items=JsonValue):
    line: int


class Span(TypedDict, extra_items=JsonValue):
    start: Position


class Diagnostic(TypedDict, extra_items=JsonValue):
    file: str
    severity: str
    message: str
    range: NotRequired[Span]
    rule: NotRequired[str]


def ruff_violation(root: str, *, found: RuffFinding) -> RuffViolation:
    location = found.get("location")
    return RuffViolation(
        path=PurePosixPath(relative(found.get("filename"), cwd=root)),
        line=location.get("row") if location else None,
        column=location.get("column") if location else None,
        code=found.get("code"),
        name=found.get("name"),
        message=found.get("message"),
    )


def ruff_violations(
    report: str,
    *,
    root: str,
) -> Result[FrozenList[RuffViolation], Malformed]:
    decoded = decoded_json(report, list[RuffFinding])
    if isinstance(decoded, Err):
        return Err(decoded.error)
    return Ok(
        FrozenList(ruff_violation(root, found=item) for item in decoded.value),
    )


def ruff_findings(
    report: str,
    *,
    root: str,
) -> Result[FrozenList[Finding], Malformed]:
    found = ruff_violations(report, root=root)
    if isinstance(found, Err):
        return Err(found.error)
    return Ok(FrozenList(map(ruff_finding, found.value)))


def ruff_scanned(listing: str, *, root: str) -> FrozenList[PurePosixPath]:
    return FrozenList(
        PurePosixPath(relative(path, cwd=root)) for path in listing.splitlines()
    )


def line_of(span: Span | None) -> int | None:
    if span is None:
        return None
    start = span.get("start")
    return start.get("line") + 1


def diagnosed(root: str, *, found: Diagnostic) -> Finding:
    return Finding(
        rule=found.get("rule") or "types",
        message=found.get("message"),
        path=PurePosixPath(relative(found.get("file"), cwd=root)),
        line=line_of(found.get("range")),
    )


def type_findings(
    report: str,
    *,
    root: str,
) -> Result[FrozenList[Finding], Malformed]:
    decoded = decoded_json(report, Mapping[str, JsonValue])
    if isinstance(decoded, Err):
        return Err(decoded.error)
    diagnostics = validated(
        decoded.value.get(DIAGNOSTICS),
        list[Diagnostic],
    )
    if isinstance(diagnostics, Err):
        return Err(diagnostics.error)
    return Ok(
        FrozenList(
            diagnosed(root, found=item)
            for item in diagnostics.value
            if item.get("severity") in REPORTED
        ),
    )
