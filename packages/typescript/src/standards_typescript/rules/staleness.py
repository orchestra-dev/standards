import re
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import UNUSED, ExceptionEntry, Exceptions, Issue
from checks.base.items import UNNAMED
from checks.base.stale import Finding, reported, stale_exceptions
from checks.base.values import Outcome, normalized
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed

from standards_typescript.rules.catalog import (
    TYPESCRIPT_PURITY,
    TYPESCRIPT_RULES,
    oxlint_rule,
)
from standards_typescript.rules.config import OxlintAnalysis
from standards_typescript.rules.layering import (
    CORE,
    IMPORT_RULE,
    LAYER_LINT_RULES,
    within,
)
from standards_typescript.rules.tool_output import KnipRow

RULE: Final = re.compile(r"([^()]+)\(([^()]+)\)")
IMPORT: Final = re.compile(r"(?: from )?'([^']+)' (?:import is|is) restricted")
RESTRICTED: Final = f"lint/eslint/{IMPORT_RULE}"


@final
@record
class Diagnostic:
    filename: str
    message: str
    code: str | None = None
    help: str | None = None


@final
@record
class LintReport:
    diagnostics: FrozenList[Diagnostic]


def result(issues: OrderedSequence[Issue]) -> Outcome:
    if not issues:
        return Outcome()
    return reported((), stale=issues)


def lint_findings(
    diagnostics: Iterable[Diagnostic],
    *,
    entries: OrderedSequence[ExceptionEntry],
) -> Iterator[Finding]:
    rules = FrozenList(entry.rule for entry in entries)
    return (
        Finding(
            path=PurePosixPath(normalized(item.filename)),
            rule=rule,
            item=UNNAMED,
        )
        for item in diagnostics
        for rule in lint_rules(item, rules=rules)
    )


def lint_rules(item: Diagnostic, *, rules: Iterable[str]) -> Iterator[str]:
    if not item.code or not (code := RULE.fullmatch(item.code)):
        return
    plugin, name = code.groups()
    rule = f"lint/{plugin}/{name}"
    yield rule
    if rule == RESTRICTED and item.help == CORE:
        yield from purity_rules(item.message, rules=rules)


def purity_rules(message: str, *, rules: Iterable[str]) -> Iterator[str]:
    module = IMPORT.search(message)
    if module is None or module.group(1).startswith("."):
        return
    yield from (
        rule
        for rule in rules
        if (purity := TYPESCRIPT_PURITY.fullmatch(rule))
        and within(module.group(1), root=purity.group(1))
    )


@final
@record
class Audit:
    report: Result[LintReport, Malformed]
    scope: FrozenOrderedSet[PurePosixPath]


def lint_report(
    audit: Audit,
    *,
    files: Iterable[PurePosixPath],
) -> Result[
    tuple[FrozenList[Diagnostic], FrozenList[PurePosixPath]], Malformed
]:
    match report := audit.report:
        case Err(error):
            return Err(error)
        case _:
            diagnostics = report.value.diagnostics
            unchecked = FrozenList(
                path for path in files if path not in audit.scope
            ) + FrozenList(
                PurePosixPath(normalized(item.filename))
                for item in diagnostics
                if not item.code
            )
    return Ok((diagnostics, unchecked))


@final
@record
class LintRule:
    plugin: str
    value: str
    analysis: OxlintAnalysis


@final
@record
class LintAudit:
    main: Audit
    imports: Audit | None = None
    untyped_rules: Result[FrozenList[LintRule], Malformed] | None = None


def lint_entries(
    audit: LintAudit,
    *,
    exceptions: Exceptions,
) -> Result[FrozenList[ExceptionEntry], Malformed]:
    entries = audited_entries("lint", exceptions=exceptions)
    rules = audit.untyped_rules
    if rules is None:
        return Ok(FrozenList(entries))
    match rules:
        case Err(error):
            return Err(error)
        case _:
            skipped = FrozenOrderedSet(
                f"lint/{rule.plugin}/{rule.value}"
                for rule in rules.value
                if rule.analysis is OxlintAnalysis.TYPE_AWARE
            )
    return Ok(
        FrozenList(entry for entry in entries if entry.rule not in skipped),
    )


def lint(
    audit: LintAudit,
    *,
    files: OrderedSequence[PurePosixPath],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    audited = lint_entries(audit, exceptions=exceptions)
    match audited:
        case Err(error):
            return Err(error)
        case _:
            main = lint_report(audit.main, files=files)
    match main:
        case Err(error):
            return Err(error)
        case _:
            entries = audited.value
    diagnostics, unchecked = main.value
    found = FrozenList(lint_findings(diagnostics, entries=entries))
    if audit.imports is None:
        return Ok(
            result(
                FrozenList(
                    stale_exceptions(entries, found=found, unchecked=unchecked)
                )
            ),
        )
    match imports := lint_report(audit.imports, files=files):
        case Err(error):
            return Err(error)
        case _:
            imported, unchecked_imports = imports.value
    standard = FrozenList(entry for entry in entries if not layer_entry(entry))
    layer_entries = FrozenList(entry for entry in entries if layer_entry(entry))
    return Ok(
        result(
            FrozenList(
                stale_exceptions(standard, found=found, unchecked=unchecked)
            )
            + FrozenList(
                stale_exceptions(
                    layer_entries,
                    found=found
                    + FrozenList(
                        lint_findings(imported, entries=layer_entries)
                    ),
                    unchecked=unchecked + unchecked_imports,
                )
            ),
        ),
    )


def layer_entry(entry: ExceptionEntry) -> bool:
    return (
        oxlint_rule(entry.rule) in LAYER_LINT_RULES
        or TYPESCRIPT_RULES.kind(entry.rule) == "purity"
    )


def audited_entries(
    family: str,
    *,
    exceptions: Exceptions,
) -> Iterator[ExceptionEntry]:
    entries = exceptions.entries
    if family == "lint":
        return (
            entry
            for entry in entries
            if TYPESCRIPT_RULES.kind(entry.rule) == "oxlint"
            or layer_entry(entry)
        )
    return (
        entry
        for entry in entries
        if entry.rule == family and entry.whole_path()
    )


def globs(family: str, *, exceptions: Exceptions) -> Iterator[str]:
    return (
        str(entry.path)
        for entry in audited_entries(family, exceptions=exceptions)
    )


def knip(
    reports: Iterable[Result[Iterable[KnipRow], Malformed]],
    *,
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    match checked := collected(reports):
        case Err(error):
            return Err(error)
        case _:
            found = FrozenList(
                Finding(path=row.file, rule=UNUSED, item=UNNAMED)
                for report in checked.value
                for row in report
                if row.issues
            )
    return Ok(
        result(
            FrozenList(
                stale_exceptions(
                    FrozenList(audited_entries(UNUSED, exceptions=exceptions)),
                    found=found,
                )
            ),
        ),
    )
