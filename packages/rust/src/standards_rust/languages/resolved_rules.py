from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Final, Never, assert_never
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
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
    tally,
)
from std.effect import Scope, Steps, do
from std.schema import Malformed
lazy from checks.languages.scanning import Scans

from standards_rust.languages import resolved, resolved_inputs
from standards_rust.languages.units import CRATES
from standards_rust.rules.catalog import allowed_macro
from standards_rust.rules.resolved import (
    MACRO,
    RULES,
    Diagnostic,
    Report,
    SerdeConversion,
    SerdeDirection,
    Site,
    described,
    findings,
)
from standards_rust.rules.serde import BOOL_CODEC, codec_matches

NO_SOURCE_HASHES: Final = FrozenOrderedDict[PurePosixPath, str]()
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


def serde_scope(report: Report) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet((*report.files, *(report.serde_sources or ())))


def is_conversion(
    proof: SerdeConversion,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> bool:
    if (
        not proof.source_type
        or not proof.target_type
        or proof.source_type == proof.target_type
    ):
        return False
    if (
        proof.implementation.path not in sources
        or proof.derive.path not in sources
    ):
        return False
    if proof.method.path != proof.implementation.path:
        return False
    match proof.direction:
        case SerdeDirection.TRY_FROM:
            return (
                proof.error is not None
                and proof.error.path == proof.implementation.path
            )
        case SerdeDirection.FROM | SerdeDirection.INTO_VIA_FROM:
            return proof.error is None
        case _:
            assert_never(proof.direction)


def covered_conversions(
    report: Report,
    *,
    project: PurePosixPath,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[SerdeConversion]:
    sources = report.serde_sources
    if sources is None or not all(
        path.is_relative_to(project) and source_hashes.get(path) == digest
        for path, digest in sources.items()
    ):
        return FrozenOrderedSet()
    return FrozenOrderedSet(
        proof
        for proof in report.serde_conversions
        if is_conversion(proof, sources=sources)
    )


def serde_conversion_sites(
    reports: OrderedSequence[Report],
    *,
    project: PurePosixPath,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[tuple[str, Site]]:
    coverage = tally(path for report in reports for path in serde_scope(report))
    confirmed = tally(
        proof
        for report in reports
        for proof in covered_conversions(
            report, project=project, source_hashes=source_hashes
        )
    )
    return FrozenOrderedSet(
        site
        for proof, count in confirmed.items()
        if coverage.get(proof.implementation.path) == count
        for site in (
            (
                ("impl-trait", proof.implementation),
                ("construct-item-impl-type", proof.error),
            )
            if proof.error is not None
            else (("impl-trait", proof.implementation),)
        )
    )


def conversion_diagnostic(
    row: Diagnostic,
    *,
    conversions: OrderedSet[tuple[str, Site]],
) -> bool:
    return any(
        row.rule == rule
        and row.site.path == site.path
        and (site.line, site.byte_column)
        <= (row.site.line, row.site.byte_column)
        < (site.end_line, site.end_byte_column)
        for rule, site in conversions
    )


def kept_diagnostic(
    row: Diagnostic,
    *,
    conversions: OrderedSet[tuple[str, Site]],
    matches: OrderedSequence[Match],
    project: PurePosixPath,
) -> bool:
    return (
        row.rule in RULES
        and not conversion_diagnostic(row, conversions=conversions)
        and not duplicates(row, matches=matches, project=project)
    )


def adjusted(
    matches: OrderedSequence[Match],
    /,
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
    source_hashes: OrderedMapping[PurePosixPath, str] = NO_SOURCE_HASHES,
) -> FrozenList[Match]:
    syntax = FrozenList((*matches, *codecs))
    conversions = serde_conversion_sites(
        reports, project=project, source_hashes=source_hashes
    )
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
            if not any(
                row.rule == rule and overlaps(row, site=site, project=project)
                for rule, site in conversions
            )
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
            if kept_diagnostic(
                row, conversions=conversions, matches=syntax, project=project
            )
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


@do
def compiler_policy(
    context: Context,
    *,
    codecs: OrderedSequence[Match],
    texts: OrderedMapping[PurePosixPath, str],
) -> Steps[ScanPolicy | Verdict, Malformed, Scope]:
    match (yield from resolved.analysed(context)):
        case Verdict() as evidence:
            return evidence
        case reports:
            project = yield from resolved.absolute(
                Path(), project=context.project
            )
            return ScanPolicy(
                allowed=allowed_macro,
                adjust=partial(
                    adjusted,
                    reports=reports,
                    project=project,
                    codecs=codecs,
                    source_hashes=FrozenOrderedDict(
                        (project / path, sha256(text.encode()).hexdigest())
                        for path, text in texts.items()
                    ),
                ),
                additional_rules=RULES,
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
    match (
        yield from compiler_policy(
            context, codecs=codecs, texts=loaded
        ).merged()
    ):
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
        )),
    )
