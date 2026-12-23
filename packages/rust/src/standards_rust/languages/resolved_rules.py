from dataclasses import replace
from functools import partial
from hashlib import sha256
from itertools import starmap
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Final, Never
lazy from collections.abc import Iterable, Iterator

import std.files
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
from std.effect import Effect, Scope, Steps, collected, do
from std.files import file_stat
from std.schema import Malformed
lazy from checks.languages.scanning import Scans

from standards_rust.languages import resolved, resolved_inputs
from standards_rust.languages.units import CRATES
from standards_rust.rules.catalog import allowed_macro
from standards_rust.rules.resolved import (
    DERIVED_SERDE_PROTOCOL,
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
    return (
        project / match.path == site.path
        and site.byte_start <= point(match) < site.byte_end
    )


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
                and row.site.byte_start == point(match)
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


def proved_protocol(protocol: Diagnostic) -> bool:
    return (
        protocol.rule == DERIVED_SERDE_PROTOCOL
        and bool(protocol.owner)
        and protocol.message in {"serialize", "deserialize"}
        and protocol.site.byte_start < protocol.site.byte_end
    )


def local_rust_file(path: PurePosixPath, *, project: PurePosixPath) -> bool:
    return path.is_relative_to(project) and path.suffix == ".rs"


def current_profile(
    report: Report,
    *,
    project: PurePosixPath,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> bool:
    stamps = report.serde_protocol_sources
    files = FrozenOrderedSet(report.files)
    return (
        report.target.source in stamps
        and stamps.keys() <= files
        and all(
            path in stamps
            for path in files
            if local_rust_file(path, project=project)
        )
        and all(
            row.site.path in stamps
            for row in report.findings
            if row.rule == DERIVED_SERDE_PROTOCOL
        )
        and all(
            stamp is not None and source_hashes.get(path) == stamp
            for path, stamp in stamps.items()
        )
    )


def proved_protocols(
    reports: Iterable[Report],
    *,
    project: PurePosixPath,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> Iterator[Diagnostic]:
    for report in reports:
        if current_profile(
            report, project=project, source_hashes=source_hashes
        ):
            yield from FrozenOrderedSet(
                filter(proved_protocol, report.findings)
            )


def protocol_files(report: Report) -> OrderedSet[PurePosixPath]:
    mentioned = (
        row.site.path
        for row in report.findings
        if row.rule == DERIVED_SERDE_PROTOCOL
    )
    return FrozenOrderedSet((
        *report.files,
        *report.serde_protocol_sources,
        *mentioned,
    ))


def serde_protocols(
    reports: OrderedSequence[Report],
    *,
    project: PurePosixPath,
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> Iterator[tuple[PurePosixPath, tuple[int, int]]]:
    if not source_hashes or any(
        report.target.source not in report.files for report in reports
    ):
        return
    proved = tally(
        proved_protocols(reports, project=project, source_hashes=source_hashes)
    )
    if not proved:
        return
    coverage = tally(
        path for report in reports for path in protocol_files(report)
    )
    for row, count in proved.items():
        if count == coverage.get(row.site.path):
            yield row.site.path, row.site.byte_start


@do
def current_source_hash(path: Path) -> Steps[str | None, OSError | ValueError]:
    resolve = partial(path.resolve, strict=True)
    canonical = yield from blocking.call(
        resolve, catching=(OSError, ValueError)
    )
    if canonical != path:
        return None
    metadata = yield from (path >> file_stat(follow_symlinks=False))
    if not S_ISREG(metadata.st_mode):
        return None
    source = yield from (path >> std.files.read(bytes))
    return digest(source)


@do
def current_source(
    path: PurePosixPath,
    stamp: str,
) -> Steps[tuple[PurePosixPath, str | None], Never]:
    file = Path(path)
    observed = yield from current_source_hash(file).merged()
    return path, stamp if observed == stamp else None


@do
def current_source_hashes(
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> Steps[FrozenOrderedDict[PurePosixPath, str], Never]:
    checks = starmap(current_source, source_hashes.items())
    checked = yield from collected(checks, at_once=1)
    return FrozenOrderedDict(
        (path, stamp) for path, stamp in checked if stamp is not None
    )


def adjusted(
    matches: OrderedSequence[Match],
    /,
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
    source_hashes: OrderedMapping[PurePosixPath, str] | None = None,
) -> FrozenList[Match]:
    proved = serde_protocols(
        reports,
        project=project,
        source_hashes=source_hashes or FrozenOrderedDict(),
    )
    protocols = FrozenOrderedSet(proved)
    syntax = FrozenList(
        row
        for row in (*matches, *codecs)
        if row.rule != "type-param"
        or (project / row.path, point(row)) not in protocols
    )
    diagnostics = findings(reports, project=project)
    allowed = FrozenOrderedSet(
        (site.path, site.byte_start)
        for report in reports
        for site in report.allowed_macros
    )
    known = allowed | FrozenOrderedSet(
        (row.site.path, row.site.byte_start)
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


def scanned_source_hashes(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
) -> OrderedMapping[PurePosixPath, str]:
    stamped = FrozenOrderedSet(
        path
        for report in reports
        for path, stamp in report.serde_protocol_sources.items()
        if stamp is not None
    )
    return FrozenOrderedDict(
        (source, digest(text.encode()))
        for path, text in texts.items()
        if (source := project / path) in stamped
        and source.is_relative_to(project)
    )


def digest(contents: bytes) -> str:
    hashed = sha256(contents)
    return hashed.hexdigest()


@do
def current_policy(
    reports: OrderedSequence[Report],
    *,
    project: PurePosixPath,
    codecs: OrderedSequence[Match],
    source_hashes: OrderedMapping[PurePosixPath, str],
) -> Steps[ScanPolicy, Never]:
    current = yield from current_source_hashes(source_hashes)
    return ScanPolicy(
        allowed=allowed_macro,
        adjust=partial(
            adjusted,
            reports=reports,
            project=project,
            codecs=codecs,
            source_hashes=current,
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
    match (yield from resolved.analysed(context)):
        case Verdict() as evidence:
            return evidence
        case reports:
            project = yield from resolved.absolute(
                Path(), project=context.project
            )
            hashes = scanned_source_hashes(
                texts, reports=reports, project=project
            )
            return current_policy(
                reports, project=project, codecs=codecs, source_hashes=hashes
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
    run = partial(enforced, scans=scans)
    return replace(
        check,
        run=Whole(run=run),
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
