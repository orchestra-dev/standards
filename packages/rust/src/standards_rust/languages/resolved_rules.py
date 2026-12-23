from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Never
lazy from collections.abc import Iterable

from checks.base.ast_grep import Match
from checks.base.items import item_at
from checks.base.values import Failed, Reason, Verdict, reason_of
from checks.languages.checkout import written_in
from checks.languages.judging import checkers_of, readable_texts
from checks.languages.scanning import ScanPolicy, scanned
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Context,
    Toolchain,
    Whole,
)
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.effect import Effect, Scope, Steps, do
from std.schema import Malformed
lazy from checks.languages.scanning import Scans
lazy from std.collections import OrderedMapping

from standards_rust.languages import doctest_guard, resolved, resolved_inputs
from standards_rust.languages.units import CRATES
from standards_rust.rules.catalog import allowed_macro
from standards_rust.rules.resolved import (
    MACRO,
    RULES,
    Diagnostic,
    Report,
    Site,
    described,
    findings,
)
from standards_rust.rules.serde import BOOL_CODEC, codec_matches

BOOLEAN_SYNTAX: Final = FrozenOrderedSet(("bool-position",))
PARSE_FALLBACK: Final = "parse-and-fallback-exception"


def point(match: Match) -> tuple[int, int]:
    return match.line, match.column


def overlaps(match: Match, *, site: Site, project: PurePosixPath) -> bool:
    return project / match.path == site.path and (
        site.line,
        site.byte_column,
    ) <= point(match) < (site.end_line, site.end_byte_column)


def duplicates(
    diagnostic: Diagnostic,
    *,
    matches: Iterable[Match],
    project: PurePosixPath,
) -> bool:
    match diagnostic.rule:
        case "serde-bool-codec":
            rules = FrozenOrderedSet((BOOL_CODEC,))
        case "bool-storage":
            rules = BOOLEAN_SYNTAX
        case "discarded-result-error":
            rules = FrozenOrderedSet((PARSE_FALLBACK,))
        case _:
            return False
    return any(
        match.rule in rules
        and overlaps(match, site=diagnostic.site, project=project)
        for match in matches
    )


def policy_finding(diagnostic: Diagnostic, *, project: PurePosixPath) -> Match:
    site = diagnostic.site
    return Match(
        path=site.path.relative_to(project),
        line=site.line,
        column=site.byte_column,
        rule=diagnostic.rule,
        message=described(diagnostic),
        item=item_at(diagnostic.owner.split("::") if diagnostic.owner else ()),
    )


def kept_syntax(
    match: Match,
    *,
    macros: OrderedSet[tuple[PurePosixPath, tuple[int, int]]],
    compiled: OrderedSet[PurePosixPath],
    project: PurePosixPath,
    diagnostics: Iterable[Diagnostic],
) -> bool:
    path = project / match.path
    match match.rule:
        case (
            "drop-fn"
            | "construct-expr-index"
            | "zip-pairs-by-position"
            | "keyed-table"
        ):
            return path not in compiled
        case "construct-expr-cast":
            return not any(
                row.rule == "const-widening"
                and row.site.path == path
                and (row.site.line, row.site.byte_column) == point(match)
                for row in diagnostics
            )
        case "serde-keys":
            required = "checked-serde"
        case "state-clone":
            required = "copy-state"
        case "tuple-ours":
            required = "tuple-arguments"
        case "construct-macro":
            return (path, point(match)) not in macros
        case "impl-trait" | "construct-item-trait" | "dyn":
            return not any(
                (
                    row.rule == match.rule
                    or (
                        match.rule == "impl-trait"
                        and row.rule == "domain-operator"
                    )
                )
                and overlaps(match, site=row.site, project=project)
                for row in diagnostics
            )
        case _:
            return True
    return not any(
        row.rule == required and overlaps(match, site=row.site, project=project)
        for row in diagnostics
    )


def adjusted(
    matches: OrderedSequence[Match],
    /,
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
) -> FrozenList[Match]:
    syntax = FrozenList((*matches, *codecs))
    diagnostics = findings(reports, project=project)
    allowed = FrozenOrderedSet(
        (site.path, (site.line, site.byte_column))
        for report in reports
        for site in report.allowed_macros
    )
    known = allowed | FrozenOrderedSet(
        (row.site.path, (row.site.line, row.site.byte_column))
        for row in diagnostics
        if row.rule == MACRO
    )
    compiled = FrozenOrderedSet(
        path for report in reports for path in report.files
    )
    return FrozenList((
        *(
            row
            for row in syntax
            if kept_syntax(
                row,
                macros=known,
                compiled=compiled,
                project=project,
                diagnostics=diagnostics,
            )
        ),
        *(
            policy_finding(row, project=project)
            for row in diagnostics
            if row.rule in RULES
            and not duplicates(row, matches=syntax, project=project)
        ),
    ))


def incomplete(syntax: Verdict, *, evidence: Verdict) -> Verdict:
    compiler = reason_of(evidence.status) or Reason(
        text="the compiler provided no resolved analysis"
    )
    if (scan := reason_of(syntax.status)) is None:
        return replace(syntax, status=Failed(reason=compiler))
    combined = Reason(
        text=f"{compiler.text}\n{scan.text}",
        fix="\n".join(fix for fix in (compiler.fix, scan.fix) if fix) or None,
    )
    return replace(syntax, status=Failed(reason=combined))


def workspace_adjusted(
    matches: OrderedSequence[Match],
    /,
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
    admitted: OrderedSet[PurePosixPath],
) -> FrozenList[Match]:
    kept = doctest_guard.kept_findings(matches, admitted=admitted)
    return adjusted(
        kept,
        reports=reports,
        project=project,
        codecs=codecs,
    )


@do
def current_policy(
    context: Context,
    *,
    analysis: doctest_guard.WorkspaceAnalysis,
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
    paths: OrderedSet[PurePosixPath],
) -> Steps[ScanPolicy, Never]:
    admitted = yield from doctest_guard.verified_guards(
        analysis=analysis,
        project=Path(project),
        snapshot=context.snapshot,
        paths=paths,
    )
    return ScanPolicy(
        allowed=allowed_macro,
        adjust=partial(
            workspace_adjusted,
            reports=analysis.reports,
            project=project,
            codecs=codecs,
            admitted=admitted,
        ),
        additional_rules=RULES,
    )


@do
def compiler_policy(
    context: Context,
    *,
    codecs: OrderedSequence[Match],
    texts: OrderedMapping[PurePosixPath, str],
) -> Steps[Effect[ScanPolicy] | Verdict, Malformed, Scope]:
    match (yield from resolved.analysed_workspace(context)):
        case Verdict() as evidence:
            return evidence
        case analysis:
            project = yield from resolved.absolute(
                Path(), project=context.project
            )
            paths = FrozenOrderedSet(
                path
                for path, text in texts.items()
                if doctest_guard.leads_with_guard(text)
            )
            return current_policy(
                context,
                analysis=analysis,
                project=project,
                codecs=codecs,
                paths=paths,
            )


@do
def enforced(context: Context, *, scans: Scans) -> Steps[Verdict, Never, Scope]:
    read = partial(
        readable_texts,
        context.project,
        paths=written_in(context, language="rust"),
    )
    match (yield from blocking.call(read).merged()):
        case Malformed() as error:
            failure = yield from resolved.unreadable(error, context=context)
            return failure
        case loaded:
            codecs = codec_matches(loaded)
    scan = partial(scanned, context, scans=scans, selected=FrozenList())
    analysis = compiler_policy(context, codecs=codecs, texts=loaded)
    match (yield from analysis.merged()):
        case Malformed() as error:
            evidence = yield from resolved.unreadable(error, context=context)
        case Verdict() as evidence:
            pass
        case policy:
            verdict = yield from scan(policy=policy)
            return verdict
    syntax = yield from scan(policy=ScanPolicy(allowed=allowed_macro))
    return incomplete(syntax, evidence=evidence)


def with_analysis(check: Check, *, context: Context, scans: Scans) -> Check:
    units = replace(
        CRATES,
        grain=resolved_inputs.workspace(context),
        config=FrozenList((*CRATES.config, *check.units.config)),
        configs=CRATES.configs | check.units.configs,
    )
    return replace(
        check,
        run=Whole(run=partial(enforced, scans=scans)),
        checkers=FrozenList((*check.checkers, *checkers_of(enforced))),
        units=units,
        options=CheckOptions(toolchain=Toolchain.PINNED),
        shipped=check.shipped
        + resolved.source_paths()
        + FrozenList((
            str(Path(__file__).absolute()),
            str(Path(resolved_inputs.__file__).absolute()),
            str(Path(doctest_guard.__file__).absolute()),
        )),
    )
