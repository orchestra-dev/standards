import re
from pathlib import PurePosixPath
from re import Match
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.values import Finding, Outcome, normalized
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

COMPILED: Final = re.compile(
    r"(?:(?P<path>.+)\((?P<line>\d+),\d+\): )?error (?P<rule>TS\d+): (?P<message>.*)",
)
KNIP_KINDS: Final = FrozenOrderedDict.of({
    "files": "unused file",
    "subpaths": "unused subpath",
    "dependencies": "unused dependency",
    "devDependencies": "unused devDependency",
    "optionalPeerDependencies": "referenced optional peerDependency",
    "unlisted": "unlisted dependency",
    "binaries": "unlisted binary",
    "unresolved": "unresolved import",
    "exports": "unused export",
    "nsExports": "export in a used namespace",
    "types": "unused exported type",
    "nsTypes": "exported type in a used namespace",
    "enumMembers": "unused exported enum member",
    "namespaceMembers": "unused exported namespace member",
    "duplicates": "duplicate export",
    "catalog": "unused catalog entry",
    "catalogReferences": "unresolved catalog reference",
    "cycles": "circular dependency",
})


@final
@record
class Span:
    line: int
    column: int


@final
@record
class OxlintDiagnostic:
    message: str
    code: str
    severity: str
    filename: str
    span: Span | None = None


@final
@record
class KnipSymbol:
    name: str
    namespace: str | None = None
    line: int | None = None

    def named(self) -> str:
        return f"{self.namespace}.{self.name}" if self.namespace else self.name


@final
@record
class KnipRow:
    file: PurePosixPath
    issues: FrozenOrderedDict[str, FrozenList[FrozenList[KnipSymbol]]]


def line_number(found: Match[str]) -> int | None:
    return int(found["line"]) if found["line"] else None


def unformatted(paths: Iterable[PurePosixPath]) -> Iterator[Finding]:
    return (
        Finding(
            rule="oxfmt",
            message="not formatted as oxfmt formats it; fix: run oxfmt on it",
            path=path,
        )
        for path in paths
    )


def compiled(lines: Iterable[str]) -> Iterator[Finding]:
    return (
        Finding(
            rule=found["rule"],
            message=found["message"],
            path=PurePosixPath(path) if (path := found["path"]) else None,
            line=line_number(found),
        )
        for line in lines
        if (found := COMPILED.fullmatch(line))
    )


def oxlint_finding(diagnostic: OxlintDiagnostic) -> Finding:
    span = diagnostic.span
    return Finding(
        rule=diagnostic.code,
        message=diagnostic.message,
        path=PurePosixPath(normalized(diagnostic.filename)),
        line=span and span.line,
    )


def oxlint_line(diagnostic: OxlintDiagnostic) -> str:
    span = diagnostic.span
    place = f":{span.line}:{span.column}" if span else ""
    severity = diagnostic.severity.capitalize()
    return (
        f"{normalized(diagnostic.filename)}{place}:"
        f" {diagnostic.message} [{severity}/{diagnostic.code}]"
    )


def oxlint(
    report: Result[OrderedSequence[OxlintDiagnostic], Malformed],
    *,
    status: int,
) -> Result[Outcome, Malformed]:
    match report:
        case Err(error):
            return Err(error)
        case _:
            diagnostics = report.value
            return Ok(
                Outcome(
                    lines=FrozenList.of(
                        oxlint_line(item) for item in diagnostics
                    ),
                    status=status,
                    findings=FrozenList.of(
                        oxlint_finding(item) for item in diagnostics
                    ),
                ),
            )


def knip_findings(row: KnipRow) -> Iterator[Finding]:
    return (
        Finding(
            rule=f"knip/{kind}",
            message=f"{KNIP_KINDS.get(kind, kind)} `{', '.join(item.named() for item in group)}`",
            path=PurePosixPath(row.file.as_posix()),
            line=next(iter(group)).line,
        )
        for kind, groups in row.issues.items()
        for group in groups
    )


def knip(
    report: Result[Iterable[KnipRow], Malformed],
    *,
    status: int,
) -> Result[Outcome, Malformed]:
    match report:
        case Err(error):
            return Err(error)
        case _:
            return Ok(
                Outcome(
                    status=status,
                    findings=FrozenList.of(
                        finding
                        for row in report.value
                        for finding in knip_findings(row)
                    ),
                ),
            )


def joined(outcomes: OrderedSequence[Outcome]) -> Outcome:
    return Outcome(
        lines=FrozenList.of(line for part in outcomes for line in part.lines),
        status=max((0, *(part.status for part in outcomes))),
        findings=FrozenList.of(
            finding for part in outcomes for finding in part.findings
        ),
    )
