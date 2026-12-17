from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from checks.base.values import Finding
from std.collections import FrozenList, FrozenOrderedSet
lazy from std.collections import OrderedSequence

from standards_rust.rules.cargo import (
    CompilerMessage,
    DiagnosticSpan,
    PrimarySpan,
    normalized_path,
    relative,
)
lazy from standards_rust.rules.cargo import Artifact, Diagnostic

REPORTED: Final = FrozenList(("error", "warning"))
ABORTING: Final = "aborting due to"
EMITTED: Final = ("warning emitted", "warnings emitted")


def primary(message: Diagnostic) -> DiagnosticSpan | None:
    return next(
        (span for span in message.spans if isinstance(span, PrimarySpan)), None
    )


def compiler_messages(
    records: Iterable[Artifact | CompilerMessage],
) -> OrderedSequence[CompilerMessage]:
    return FrozenList(
        record for record in records if isinstance(record, CompilerMessage)
    )


def tally(message: Diagnostic) -> bool:
    return message.message.startswith(ABORTING) or message.message.endswith(
        EMITTED,
    )


def rendered_messages(messages: Iterable[CompilerMessage]) -> str:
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
    root: PurePosixPath,
) -> Finding:
    rule = message.code.code if message.code else "rustc"
    path = relative(normalized_path(span.file_name), root=root)
    if path.is_absolute() or (len(path.parts) > 1 and path.parts[0] == ".."):
        return Finding(rule=rule, message=message.message)
    return Finding(
        rule=rule,
        message=message.message,
        path=path,
        line=span.line_start,
    )


def clippy_findings(
    root: PurePosixPath,
    *,
    messages: Iterable[CompilerMessage],
) -> FrozenList[Finding]:
    return FrozenList(
        FrozenOrderedSet(
            clippy_finding(message, span=span, root=root)
            for record in messages
            if (message := record.message).level in REPORTED
            and (span := primary(message)) is not None
        ),
    )
