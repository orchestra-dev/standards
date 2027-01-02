from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Never
lazy from collections.abc import Iterable

from checks.base.ast_grep import Match
from checks.base.items import item_at
from checks.base.values import Failed, Reason, Verdict, reason_of
from checks.languages.checkout import written_in
from checks.languages.judging import checkers_of, texts_read
from checks.languages.scanning import ScanPolicy, scanned
from checks.plan.declaration import (
    Check,
    CheckOptions,
    Context,
    Toolchain,
    Whole,
)
from checks.plan.units import Units
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import grouped
from std.effect import Scope, Steps, do
from std.record import amend, to
from std.schema import Malformed
lazy from checks.languages.scanning import Scans

from standards_rust.languages import resolved, resolved_inputs
from standards_rust.languages.units import CRATES
from standards_rust.rules.catalog import allowed_macro
from standards_rust.rules.resolved import (
    MACRO,
    RULES,
    SOURCE_PROOFS,
    Diagnostic,
    Report,
    Site,
    described,
    proven_at_span,
    syntax_evidence,
)
from standards_rust.rules.serde import BOOL_CODEC, codec_matches
from standards_rust.rules.sources import RUST_CODE

NO_HASHES: Final = FrozenOrderedDict[PurePosixPath, str]()
BOOLEAN_SYNTAX: Final = FrozenOrderedSet("bool-position")
PARSE_FALLBACK: Final = "parse-and-fallback-exception"
SPAN_PROOF: Final = FrozenOrderedDict.of({
    "bool-bound": "predicate-use",
    "bool-literal": "api-boolean",
}) | FrozenOrderedDict.of_pairs(
    (rule, proof) for proof, rule in SOURCE_PROOFS.items()
)
EXACT_PROOF: Final = FrozenOrderedDict.of({
    "field-position": "external-position",
    "name-words": "product-name",
    "lift-eq": "iterator-comparison",
    "construct-expr-infer": "discarded-result-error",
    "assign-field": "discarded-result-error",
    "construct-expr-cast": "const-widening",
})

COVERING_PROOFS: Final = FrozenOrderedDict.of({
    "impl-trait-arg": ("shared-bound", "library-input"),
    "static-str": ("trait-scalar",),
    "bool-position": ("trait-scalar",),
    "construct-generics-assoc-binding": ("shared-bound",),
    "serde-keys": ("checked-serde",),
    "tuple-ours": ("tuple-arguments", "trait-tuple"),
    "construct-item-trait": ("construct-item-trait", "trait-bound"),
    "dyn": ("dyn",),
})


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
            rules = FrozenOrderedSet(BOOL_CODEC)
        case "bool-storage":
            rules = BOOLEAN_SYNTAX
        case "discarded-result-error":
            rules = FrozenOrderedSet(PARSE_FALLBACK)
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


def proven_syntax(
    match: Match,
    *,
    diagnostics: OrderedSequence[Diagnostic],
) -> bool:
    proof = SPAN_PROOF.get(match.rule)
    return proof is not None and proven_at_span(
        match, proof=proof, diagnostics=diagnostics
    )


def kept_syntax(
    match: Match,
    *,
    macros: OrderedSet[tuple[PurePosixPath, tuple[int, int]]],
    compiled: OrderedSet[PurePosixPath],
    project: PurePosixPath,
    diagnostics: OrderedSequence[Diagnostic],
) -> bool:
    path = project / match.path
    if proven_syntax(match, diagnostics=diagnostics) or (
        match.rule == "tuple-ours"
        and (
            proven_at_span(
                match, proof="borrowed-pair", diagnostics=diagnostics
            )
            or (
                RUST_CODE.side(match.path) == "tests"
                and proven_at_span(
                    match, proof="fixture-result", diagnostics=diagnostics
                )
            )
        )
    ):
        return False
    if proof := EXACT_PROOF.get(match.rule):
        at_point = FrozenOrderedSet.of(
            row.rule
            for row in diagnostics
            if row.site.path == path
            and (row.site.line, row.site.column - 1) == point(match)
        )
        return proof not in at_point
    match match.rule:
        case (
            "drop-fn"
            | "vis-crate"
            | "impl-trait"
            | "construct-item-impl-type"
            | "type-param"
            | "construct-expr-index"
            | "zip-pairs-by-position"
            | "keyed-table"
        ):
            return path not in compiled
        case "bool-literal":
            return RUST_CODE.side(match.path) != "tests"
        case "construct-macro" if (path, point(match)) in macros:
            return False
        case "construct-macro":
            required = (
                ("test-trait-body", "test-stub")
                if match.macro in {"panic", "core::panic", "std::panic"}
                and RUST_CODE.side(match.path) == "tests"
                else ()
            )
        case _:
            required = COVERING_PROOFS.get(match.rule, ())
    return not any(
        row.rule in required and overlaps(match, site=row.site, project=project)
        for row in diagnostics
    )


def adjusted(
    matches: OrderedSequence[Match],
    /,
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
    hashes: OrderedMapping[PurePosixPath, str] = NO_HASHES,
) -> FrozenList[Match]:
    def source(row: Diagnostic) -> PurePosixPath:
        return row.site.path

    syntax = FrozenList(*matches, *codecs)
    private_fields = FrozenOrderedSet.of(
        (row.path, point(row))
        for row in syntax
        if row.rule == "pub-field-private-struct"
    )
    diagnostics = syntax_evidence(
        syntax, reports=reports, project=project, hashes=hashes
    )
    by_source = diagnostics ^ grouped(by=source)
    no_diagnostics = FrozenList[Diagnostic]()
    allowed = FrozenOrderedSet.of(
        (site.path, (site.line, site.byte_column))
        for report in reports
        for site in report.allowed_macros
    )
    known = allowed | FrozenOrderedSet.of(
        (row.site.path, (row.site.line, row.site.byte_column))
        for row in diagnostics
        if row.rule == MACRO
    )
    compiled = FrozenOrderedSet.of(
        path for report in reports for path in report.files
    )
    policy = FrozenList.of(
        row
        for row in diagnostics
        if row.rule in RULES
        and not duplicates(row, matches=syntax, project=project)
    )
    return FrozenList(
        *(
            row
            for row in syntax
            if (
                row.rule != "vis-crate"
                or (row.path, point(row)) not in private_fields
            )
            and kept_syntax(
                row,
                macros=known,
                compiled=compiled,
                project=project,
                diagnostics=by_source.get(project / row.path, no_diagnostics),
            )
        ),
        *(
            policy_finding(row, project=project)
            for row in policy
            if (
                row.rule != "vis-crate"
                or (
                    row.site.path.relative_to(project),
                    (row.site.line, row.site.byte_column),
                )
                not in private_fields
            )
        ),
    )


def incomplete(syntax: Verdict, *, evidence: Verdict) -> Verdict:
    compiler = reason_of(evidence.status) or Reason(
        text="the compiler provided no resolved analysis"
    )
    if (scan := reason_of(syntax.status)) is None:
        return amend(syntax, to(Verdict, status=Failed(reason=compiler)))
    combined = Reason(
        text=f"{compiler.text}\n{scan.text}",
        fix="\n".join(fix for fix in (compiler.fix, scan.fix) if fix) or None,
    )
    return amend(syntax, to(Verdict, status=Failed(reason=combined)))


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
            hashes = yield from resolved.confirmed_sources(
                Path(project), reports=reports, texts=texts
            )
            return ScanPolicy(
                allowed=allowed_macro,
                adjust=partial(
                    adjusted,
                    reports=reports,
                    project=project,
                    codecs=codecs,
                    hashes=hashes,
                ),
                additional_rules=RULES,
            )


@do
def enforced(context: Context, *, scans: Scans) -> Steps[Verdict, Never, Scope]:
    read = context.project >> texts_read(
        paths=written_in(context, language="rust")
    )
    match (yield from read.merged()):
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
    units = amend(
        CRATES,
        to(
            Units,
            grain=resolved_inputs.workspace(context),
            config=FrozenList(*CRATES.config, *check.units.config),
            configs=CRATES.configs | check.units.configs,
        ),
    )
    return amend(
        check,
        to(
            Check,
            run=Whole(run=partial(enforced, scans=scans)),
            checkers=FrozenList(*check.checkers, *checkers_of(enforced)),
            units=units,
            options=CheckOptions(toolchain=Toolchain.PINNED),
            shipped=check.shipped
            + resolved.source_paths()
            + FrozenList(
                str(Path(__file__).absolute()),
                str(Path(resolved_inputs.__file__).absolute()),
            ),
        ),
    )
