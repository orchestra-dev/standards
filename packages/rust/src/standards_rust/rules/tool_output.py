from pathlib import PurePath, PurePosixPath
from typing import Final
lazy from collections.abc import Sequence

from checks.base.values import Finding
from std.collections import FrozenList, FrozenOrderedSet
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.schema import Records

from standards_rust.rules.cargo import (
    CompilerMessage,
    DiagnosticSpan,
    PrimarySpan,
    cargo_records,
    relative,
)
lazy from standards_rust.rules.cargo import Diagnostic

REPORTED: Final = FrozenList(("error", "warning"))
ABORTING: Final = "aborting due to"
EMITTED: Final = ("warning emitted", "warnings emitted")


def primary(message: Diagnostic) -> DiagnosticSpan | None:
    return next(
        (span for span in message.spans if isinstance(span, PrimarySpan)), None
    )


def compiler_messages(
    text: str,
    *,
    records: Records,
) -> Result[FrozenList[CompilerMessage], Malformed]:
    found = cargo_records(text, records=records)
    if isinstance(found, Err):
        return Err(found.error)
    return Ok(
        FrozenList(
            record
            for record in found.value
            if isinstance(record, CompilerMessage)
        ),
    )


def tally(message: Diagnostic) -> bool:
    return message.message.startswith(ABORTING) or message.message.endswith(
        EMITTED,
    )


def rendered_messages(messages: Sequence[CompilerMessage]) -> str:
    return "".join(
        FrozenOrderedSet(
            found.message.rendered or ""
            for found in messages
            if not tally(found.message)
        ),
    )


def clippy_finding(
    message: Diagnostic,
    *,
    span: DiagnosticSpan,
    root: str,
) -> Finding:
    rule = message.code.code if message.code else "rustc"
    path = relative(span.file_name, root=root)
    if PurePath(path).is_absolute() or path.startswith("../"):
        return Finding(rule=rule, message=message.message)
    return Finding(
        rule=rule,
        message=message.message,
        path=PurePosixPath(path),
        line=span.line_start,
    )


def clippy_findings(
    root: str,
    *,
    messages: Sequence[CompilerMessage],
) -> FrozenList[Finding]:
    return FrozenList(
        FrozenOrderedSet(
            clippy_finding(message, span=span, root=root)
            for record in messages
            if (message := record.message).level in REPORTED
            and (span := primary(message)) is not None
        ),
    )
