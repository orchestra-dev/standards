import re
from dataclasses import field, replace
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import checks.base.stale
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Reach, Topic
from checks.base.items import UNNAMED
from checks.base.stale import reported, stale_exceptions
from checks.base.values import Outcome, normalized, text
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    ReadableMapping,
    ReadableSequence,
)
from std.record import stateful
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records

from standards_rust.rules.api import Finding
from standards_rust.rules.cargo import (
    CargoMetadata,
    CompilerMessage,
    Diagnostic,
    Library,
    PrimarySpan,
    cargo_records,
    core_packages,
    library_of,
    relative,
)
from standards_rust.rules.catalog import BOX
from standards_rust.rules.clippy import KEEP_PLAIN, POINTERS
from standards_rust.rules.rust_paths import rust_path
from standards_rust.rules.verdicts import RunCompletion

NO_POINTER: Final = (
    f"{KEEP_PLAIN}, or, if it can't apply, a `box` exception with its reason"
)
BUILDS_NO_STD: Final = "make the core build under `#![no_std]`, moving what needs std into the shell"
DISALLOWED: Final = "clippy::disallowed_types"
QUOTED: Final = re.compile(r"`([^`]+)`")
NO_STD: Final = re.compile(
    r"#!\[(?:no_std|cfg_attr\(not\(test\),\s*no_std\))\]",
)
STD: Final = re.compile(r"\bextern\s+crate\s+std\b")
TEST_ONLY: Final = "#[cfg(test)]"
UNCONDITIONAL: Final = (
    "the root doesn't declare `#![no_std]` unconditionally; fix: put"
    " `#![no_std]` at the top of the root"
)
TESTS_ONLY: Final = (
    f"`extern crate std` outside `{TEST_ONLY}`; fix: put `{TEST_ONLY}` on"
    " the line before it, and move the I/O into the shell"
)
CORE: Final = "core"
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(CORE): Guided(
        note=(
            "start a core library's root with `#![no_std]`, put `#[cfg(test)]`"
            " on the line before any `extern crate std`, and do the I/O in the"
            " shell"
        ),
        topic=Topic.MODULES,
        reach=Reach.CORE,
    ),
    RuleId(BOX): Guided(
        note=(
            "keep a recursive type's parts in a `Vec` and refer to them by"
            " index, in place of `Box`, `Rc` or `Arc`"
        ),
        topic=Topic.TYPES,
        reach=Reach.CORE,
    ),
})


def libraries(metadata: CargoMetadata) -> OrderedSequence[Library]:
    return FrozenList(
        library
        for package in core_packages(metadata.packages)
        for library in library_of(package, root=metadata.root)
    )


def core_files(
    found: ReadableSequence[Library],
    *,
    files: Iterable[str],
) -> Iterator[str]:
    return (
        file for file in files if any(library.holds(file) for library in found)
    )


def before_comment(line: str) -> str:
    code, _, _ = line.partition("//")
    return code.strip()


def code_lines(source: str) -> Iterator[str]:
    return map(before_comment, source.splitlines())


def std_findings(path: str, *, source: str) -> Iterator[Finding]:
    code = FrozenList(
        (number, line)
        for number, line in enumerate(code_lines(source), start=1)
        if line
    )
    for index, (number, line) in enumerate(code):
        before = FrozenList(previous for _, previous in code[index - 1 : index])
        if (
            STD.search(line)
            and not line.startswith(TEST_ONLY)
            and TEST_ONLY not in before
        ):
            yield Finding(
                path=PurePosixPath(path),
                line=number,
                message=TESTS_ONLY,
            )


def source_findings(
    found: ReadableSequence[Library],
    *,
    files: Iterable[str],
    texts: ReadableMapping[str, str],
) -> Iterator[Finding]:
    for library in found:
        root = texts.get(library.root)
        if root is not None and not any(
            NO_STD.fullmatch(line) for line in code_lines(root)
        ):
            yield Finding(
                path=PurePosixPath(library.root),
                line=1,
                message=UNCONDITIONAL,
            )
    for file in core_files(found, files=files):
        yield from std_findings(file, source=text(texts, path=file))


def primary(message: Diagnostic, *, root: str) -> Finding | None:
    span = next(
        (span for span in message.spans if isinstance(span, PrimarySpan)), None
    )
    return (
        Finding(
            path=PurePosixPath(relative(span.file_name, root=root)),
            line=span.line_start or 0,
        )
        if span is not None
        else None
    )


def pointer_of(message: Diagnostic) -> str:
    code = message.code
    named = QUOTED.search(message.message)
    if (
        code is None
        or code.code != DISALLOWED
        or named is None
        or rust_path(named.group(1)) not in POINTERS
    ):
        return ""
    return named.group(1)


def sourceless_at_target_root(where: Finding, *, target_root: str) -> Finding:
    return (
        where
        if where.path.suffix == ".rs"
        else Finding(path=PurePosixPath(target_root), line=1)
    )


def diagnostic_finding(
    record: CompilerMessage,
    *,
    sources: ReadableSequence[str],
    root: str,
) -> Finding | None:
    message = record.message
    where = primary(message, root=root)
    if where is None:
        return None
    target = record.target.src_path
    if message.level == "error":
        located = sourceless_at_target_root(
            where,
            target_root=relative(target, root=root),
        )
        return replace(
            located,
            message=f"{message.message}; fix: {BUILDS_NO_STD}",
        )
    pointer = pointer_of(message)
    source = normalized(str(target))
    if not pointer or source not in sources:
        return None
    return replace(
        where,
        message=f"uses `{pointer}`; fix: {NO_POINTER}",
        rule=BOX,
    )


def diagnostic_findings(
    ran: CoreRun,
    *,
    found: Iterable[Library],
    root: str,
) -> Result[FrozenList[Finding], Malformed]:
    if ran.diagnostics is None:
        return Ok(FrozenList())
    records = cargo_records(ran.diagnostics, records=ran.records)
    if isinstance(records, Err):
        return Err(records.error)
    sources = FrozenList(library.source for library in found)
    return Ok(
        FrozenList(
            finding
            for message in records.value
            if isinstance(message, CompilerMessage)
            and (
                finding := diagnostic_finding(
                    message,
                    sources=sources,
                    root=root,
                )
            )
        ),
    )


def sources_of(
    found: ReadableSequence[Library],
    *,
    files: Iterable[str],
) -> FrozenList[str]:
    roots = FrozenList(library.root for library in found)
    return FrozenList(
        FrozenOrderedSet((*roots, *core_files(found, files=files))),
    )


@final
@stateful
class CoreRun:
    metadata: CargoMetadata
    diagnostics: str | None
    completed: RunCompletion = RunCompletion.INCOMPLETE
    records: Records = field(default_factory=FrozenOrderedDict)


def run(
    ran: CoreRun,
    *,
    found: ReadableSequence[Library],
    files: Iterable[str],
    sources: ReadableMapping[str, str],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    root = ran.metadata.root
    diagnosed = diagnostic_findings(ran, found=found, root=root)
    if isinstance(diagnosed, Err):
        return Err(diagnosed.error)
    findings = FrozenList((
        *source_findings(found, files=files, texts=sources),
        *diagnosed.value,
    ))
    pointers = FrozenList(
        checks.base.stale.Finding(
            path=finding.path,
            rule=BOX,
            item=UNNAMED,
        )
        for finding in findings
        if finding.rule == BOX
    )
    stale = (
        stale_exceptions(exceptions.entries, found=pointers, rule=BOX)
        if ran.completed is RunCompletion.COMPLETE
        and ran.diagnostics is not None
        else FrozenList()
    )
    names = " ".join(FrozenOrderedSet(library.name for library in found))
    return Ok(
        reported(
            FrozenList(
                finding.reported("core")
                for finding in sorted(
                    FrozenOrderedSet(findings),
                    key=lambda f: (f.path, f.line, f.message),
                )
                if not exceptions.covers(
                    finding.rule,
                    path=finding.path.as_posix(),
                    item=UNNAMED,
                )
            ),
            stale=stale,
            passing=f"no_std: {names}" if names else "no libraries",
        ),
    )
