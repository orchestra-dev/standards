from enum import Enum
from pathlib import PurePosixPath
from re import fullmatch
from typing import Final, NamedTuple, final
lazy from collections.abc import Iterable

from checks.base import stale
from checks.base.ast_grep import Match, Position, Span
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import item_at
from checks.base.values import Finding, Outcome
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.consumers import tallied
from std.record import record
lazy from checks.base.exceptions import Exceptions

from standards_rust.rules.serde import BOOL_CODEC

CHECK: Final = "resolved"
BOOLEAN_STORAGE: Final = "bool-storage"
DISCARDED_ERROR: Final = "discarded-result-error"
DROP_FUNCTION: Final = "drop-fn"
MACRO: Final = "construct-macro"
NUMERIC_CHOICE: Final = "numeric-choice"
TRAIT_IMPL: Final = "impl-trait"
TRAIT_DEF: Final = "construct-item-trait"
TRAIT_OBJECT: Final = "dyn"

TUPLE_ARGUMENTS: Final = "tuple-arguments"
SOURCE_PROOFS: Final = FrozenOrderedDict.of({
    "guard-sibling": "guard-fallback",
    "previous-field": "choose-default",
    "distinct-predicate-inputs": "repeated-function-or-chain",
    "map-pair": "tuple-ours",
    "ordered-key": "ord-host",
})
REQUIRE_AGREEMENT: Final = FrozenOrderedSet(
    *SOURCE_PROOFS,
    "predicate-use",
    "borrowed-pair",
    "select-before-call",
    "external-position",
    "iterator-comparison",
    "product-name",
    "trait-bound",
    "shared-bound",
    "api-boolean",
    "trait-tuple",
    "library-input",
    "trait-scalar",
    "test-trait-body",
    "test-stub",
    "fixture-result",
    "const-widening",
)

GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId("model-state-clone"): Guided(
        note="Review whether two independent copies advance the same live state. Keep snapshots and copies used to stage a change until it succeeds.",
        topic=Topic.TYPES,
    ),
    RuleId("model-shared-owner"): Guided(
        note="Check where the value crosses a thread boundary. Otherwise give it one owner and borrow it or pass a key.",
        topic=Topic.TYPES,
    ),
    RuleId("model-collected-iterator"): Guided(
        note="Consider returning impl Iterator. Check whether early exit or delayed evaluation would skip required work or change when it runs.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("shared-owner"): Guided(
        note="Give each value one owner. Borrow it for a call or pass a key or index. Reserve Arc for values shared across threads.",
        topic=Topic.TYPES,
    ),
    RuleId("hash-order"): Guided(
        note="Use an ordered collection or sort the complete sequence before selecting a position or performing ordered work. Keep hash lookups and membership tests when their order is immaterial.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-configuration-source"): Guided(
        note="Choose the active configuration at the boundary. Use it for admission, restoration and the next operation on the same state. Exercise a contrasting configuration and keep independent variants selectable.",
        topic=Topic.TYPES,
    ),
    RuleId("model-lookup-agreement"): Guided(
        note="When a key names one asset, resolve it through one checked lookup shared by validation and use. Reject missing, duplicate and unusable declarations. Test both duplicate orders. Keep priority explicit when several rows may qualify.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-test-sequence"): Guided(
        note="Require a nonempty collection at decode when a suite promises cases. Check empty input and a wrong answer independently. An individual case may expect no effects.",
        topic=Topic.TESTS,
    ),
    RuleId("model-program-roles"): Guided(
        note="Validate executable data for each role at construction and decode. Use checked types for distinct guarantees such as a finite sequence and a loop. Check empty programs, endings and jump targets. Share the interpreter.",
        topic=Topic.TYPES,
    ),
    RuleId("model-restored-progress"): Guided(
        note="Derive redundant progress from the authoritative position or check agreement when restoring against the current program. Preserve saturation and wraparound. Test the next step and keep independent clocks separate.",
        topic=Topic.TYPES,
    ),
    RuleId("model-bounded-truncation"): Guided(
        note="Reject excess authored input before bounded consumption. Read at most one extra element to detect overflow and use the checked constructor. Name deliberate truncation explicitly.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-single-winner"): Guided(
        note="When competing rules must pick one winner, check every reachable nonempty set of eligible rows for exactly one winner. Test ties, cycles and the empty fallback. Keep first-match priority and cumulative effects separate.",
        topic=Topic.CONTROL_FLOW,
    ),
    RuleId("threshold-order"): Guided(
        note="Order first-match integer thresholds strictly. Increase upper bounds and decrease lower bounds. Preserve intentional overlaps in general priority tables.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-threshold-boundaries"): Guided(
        note="Test both sides of each threshold, including equality and the final fallback. Use expected results independent of the table.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-run-extent"): Guided(
        note="Check combined run lengths against the destination before writing. Account for every gap and retained region. Reject overflow, excess and shortfall. Preserve deliberate best-effort writes.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("constant-fallback"): Guided(
        note="Reject invalid authored quantities during constant evaluation. Pass checked values to constructors. Apply a specified default or saturation explicitly when reading the input.",
        topic=Topic.TYPES,
    ),
    RuleId("model-transition"): Guided(
        note="When a transition fixes both a destination and a one-time effect, name the transition and construct both together. Keep independently variable effects separate.",
        topic=Topic.TYPES,
    ),
    RuleId("model-cycle-search"): Guided(
        note="Bound a repeating iterator before a search or use a type that guarantees termination. Test an absent match and wraparound. Keep bounded repetition and deliberate streams.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-ordered-priority"): Guided(
        note="When the first eligible row wins, put keys and actions in priority order and select the first match. Keep separate steps when several actions can run or checking a key has effects.",
        topic=Topic.CONTROL_FLOW,
    ),
    RuleId("model-shared-progression"): Guided(
        note="When states share a progression, define the next step on the sequence type. Let each enclosing state decide what completion means. Preserve distinct paths that skip or reverse steps.",
        topic=Topic.TYPES,
    ),
    RuleId("exhaustive-traversal"): Guided(
        note="Derive an exhaustive traversal from the type or verify that every member occurs once. The compiler checks unit enum lists named `ALL` or `ALL_BY_…`. Test meaningful order independently. Keep intentional subsets and repeating schedules separate.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-explicit-mapping"): Guided(
        note="Map a quantity to a different concept with an explicit match or a table named for the relationship. Use a list of all variants for traversal or for an actual position.",
        topic=Topic.CONTROL_FLOW,
    ),
    RuleId("model-shared-payload"): Guided(
        note="When variants share a payload and processing steps, carry their distinction in a named mode field. Keep separate cases when their invariants or operations differ.",
        topic=Topic.TYPES,
    ),
    RuleId("model-keyed-record"): Guided(
        note="Review map fields read together with the same key. Group related settings in one record per key. Keep independent collections separate and check any change to serialized data.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("select-before-call"): Guided(
        note="When a plain local choice selects one constant Copy argument for the same method on the same receiver, select the argument first and call once. Preserve evaluation order and the lifetime of the matched value.",
        topic=Topic.CONTROL_FLOW,
    ),
    RuleId("domain-arithmetic"): Guided(
        note="Write `+` and `-` for total operations on concrete local domain values. Configure exact ordered Clippy operand pairs and keep other arithmetic explicit.",
        topic=Topic.TYPES,
    ),
    RuleId("redundant-option-default"): Guided(
        note="Omit a plain default on an optional named TOML fixture field. Keep custom defaults and decoders.",
        topic=Topic.TYPES,
    ),
    RuleId("duplicate-fixture-enum"): Guided(
        note="Deserialize the domain enum directly when both mappings preserve every variant and its wire name.",
        topic=Topic.TYPES,
    ),
    RuleId("partial-byte-record"): Guided(
        note="Require an empty remainder when splitting raw bytes into records. Return an error for a partial record.",
        topic=Topic.TYPES,
    ),
    RuleId("narrow-zip-counter"): Guided(
        note="Bound the counter or enumerate and convert each index with a checked conversion.",
        topic=Topic.TYPES,
    ),
    RuleId("checked-vector-escape"): Guided(
        note="Expose slices so callers can replace elements while the owner preserves its checked length.",
        topic=Topic.TYPES,
    ),
    RuleId("cloned-wire-vector"): Guided(
        note="Serialize the vector newtype directly. Keep the fallible conversion on decode.",
        topic=Topic.TYPES,
    ),
    RuleId("iterator-result-loss"): Guided(
        note="Preserve failures with `?` or collect into a Result. When searching among domain values, `filter_map` can skip conversions rejected by `TryFrom`. Keep integer conversion errors visible.",
        topic=Topic.ERRORS,
    ),
    RuleId("fold-accumulator"): Guided(
        note="Carry the changing value through the fold and return the next value at every step. Use a loop for ordered actions. Use `last` when the final item itself is the answer.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("map-last-state"): Guided(
        note="When every step matters, carry state and the last output together through a fold or use a loop. Preserve empty input and a final absent output. Taking only the last input skips earlier steps.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("model-iterator-state"): Guided(
        note="Derive each mapped value from the item and immutable inputs. Pass changing state explicitly to `fold` for a final value or `scan` for successive values. Keep ordered actions in a loop.",
        topic=Topic.COLLECTIONS,
    ),
    RuleId("filter-map-conversion"): Guided(
        note="Collect checked conversions into a Result and propagate the failure before using the sequence.",
        topic=Topic.TYPES,
    ),
    RuleId(TUPLE_ARGUMENTS): Guided(
        note="Count the receiver and tuple components recursively toward the six-input limit. Move related data and its operations to a named domain type.",
        topic=Topic.TYPES,
    ),
    RuleId(BOOLEAN_STORAGE): Guided(
        note="Store the keys for membership or represent retained cases with a named enum.",
        topic=Topic.TYPES,
    ),
    RuleId(DISCARDED_ERROR): Guided(
        note="Propagate a Result error with `?` or handle it explicitly with a named failure.",
        topic=Topic.ERRORS,
    ),
    RuleId(NUMERIC_CHOICE): Guided(
        note="Store and encode the named cases of a choice in data fields.",
        topic=Topic.TYPES,
    ),
})
RULES: Final = FrozenOrderedSet[str](
    "shared-owner",
    "hash-order",
    "threshold-order",
    "constant-fallback",
    "exhaustive-traversal",
    "select-before-call",
    "domain-arithmetic",
    "construct-expr-index",
    "construct-expr-cast",
    "keyed-table",
    "iterator-result-loss",
    "fold-accumulator",
    "map-last-state",
    "filter-map-conversion",
    "partial-byte-record",
    "narrow-zip-counter",
    "redundant-option-default",
    "duplicate-fixture-enum",
    "required-fixture",
    "checked-vector-escape",
    "cloned-wire-vector",
    "zip-pairs-by-position",
    TUPLE_ARGUMENTS,
    BOOL_CODEC,
    BOOLEAN_STORAGE,
    DISCARDED_ERROR,
    NUMERIC_CHOICE,
    DROP_FUNCTION,
    MACRO,
    TRAIT_IMPL,
    "vis-crate",
    "construct-item-impl-type",
    "type-param",
    TRAIT_DEF,
    TRAIT_OBJECT,
)


class TargetKind(Enum):
    BUILD = "build"
    TEST = "test"


@final
@record
class Target:
    manifest: PurePosixPath
    source: PurePosixPath
    profile: TargetKind
    features: FrozenList[str]


@final
@record
class Site:
    path: PurePosixPath
    line: int
    column: int
    byte_column: int
    end_line: int
    end_column: int
    end_byte_column: int


@final
@record
class SourceProof:
    source_sha256: str
    identity_sha256: str
    sites: int


@final
@record
class Diagnostic:
    site: Site
    rule: str
    owner: str
    message: str
    proof: SourceProof | None = None


@final
@record
class Report:
    target: Target
    package: str
    platform: str
    files: FrozenList[PurePosixPath]
    findings: FrozenList[Diagnostic]
    allowed_macros: FrozenList[Site]


def uncovered(
    expected: Iterable[Target],
    *,
    observed: Iterable[Target],
) -> OrderedSequence[Target]:
    wanted = expected ^ tallied()
    found = observed ^ tallied()
    return FrozenList.of(
        target
        for target in FrozenOrderedSet(*wanted, *found)
        if wanted.get(target, 0) != found.get(target, 0)
    )


def findings(
    reports: Iterable[Report],
    *,
    project: PurePosixPath,
) -> OrderedSequence[Diagnostic]:
    compiled = FrozenList.of(reports)
    owners = (
        path
        for report in compiled
        for path in FrozenOrderedSet.of(report.files)
    ) ^ tallied()
    agreed = (
        row
        for report in compiled
        for row in FrozenOrderedSet.of(report.findings)
        if row.rule in REQUIRE_AGREEMENT and row.site.path in report.files
    ) ^ tallied()
    diagnostics = FrozenOrderedSet.of(
        diagnostic
        for report in compiled
        for diagnostic in report.findings
        if diagnostic.site.path.is_relative_to(project)
        and (
            diagnostic.rule not in REQUIRE_AGREEMENT
            or agreed.get(diagnostic, 0) == owners.get(diagnostic.site.path)
        )
    )
    return FrozenList.of(
        sorted(
            diagnostics,
            key=order_of,
        )
    )


def source_span(match: Match) -> Span | None:
    return (
        Span(
            start=Position(line=match.line, column=match.column),
            end=match.end,
        )
        if match.end is not None
        else None
    )


def compiler_span(site: Site) -> Span:
    return Span(
        start=Position(line=site.line, column=site.column - 1),
        end=Position(line=site.end_line, column=site.end_column - 1),
    )


def proven_at_span(
    match: Match,
    *,
    proof: str,
    diagnostics: OrderedSequence[Diagnostic],
) -> bool:
    span = source_span(match)
    if span is None:
        return False
    relevant = FrozenOrderedSet(proof, MACRO)
    at_span = FrozenOrderedSet.of(
        row.rule
        for row in diagnostics
        if row.rule in relevant and compiler_span(row.site) == span
    )
    return proof in at_span and MACRO not in at_span


def complete_groups(
    rows: OrderedSequence[Diagnostic],
) -> OrderedSequence[Diagnostic]:
    grouped = FrozenOrderedSet("map-pair", "guard-sibling")
    counts = (
        (row.rule, row.site.path, row.proof)
        for row in rows
        if row.rule in grouped
    ) ^ tallied()
    return FrozenList.of(
        row
        for row in rows
        if row.rule not in grouped
        or (
            row.proof is not None
            and counts.get((row.rule, row.site.path, row.proof))
            == row.proof.sites
        )
    )


def syntax_evidence(
    syntax: OrderedSequence[Match],
    *,
    reports: OrderedSequence[Report],
    project: PurePosixPath,
    hashes: OrderedMapping[PurePosixPath, str],
) -> OrderedSequence[Diagnostic]:
    candidates = (
        (row.rule, project / row.path, span)
        for row in syntax
        if row.rule in SOURCE_PROOFS.values()
        and (span := source_span(row)) is not None
    ) ^ tallied()
    repeated = FrozenOrderedSet.of(
        key
        for report in reports
        for key, occurrences in (
            (
                (row.rule, row.site)
                for row in report.findings
                if row.rule in SOURCE_PROOFS and row.site.path in report.files
            )
            ^ tallied()
        ).items()
        if occurrences > 1
    )
    complete = all(report.target.source in report.files for report in reports)

    def confirmed(row: Diagnostic) -> bool:
        site = row.site
        proof = row.proof
        rule = SOURCE_PROOFS.get(row.rule)
        return rule is None or (
            complete
            and proof is not None
            and fullmatch(r"[a-f0-9]{64}", proof.identity_sha256) is not None
            and hashes.get(site.path) == proof.source_sha256
            and (row.rule, site) not in repeated
            and candidates.get((rule, site.path, compiler_span(site))) == 1
        )

    return complete_groups(
        FrozenList.of(
            row for row in findings(reports, project=project) if confirmed(row)
        )
    )


class FindingOrder(NamedTuple):
    path: PurePosixPath
    line: int
    column: int
    rule: str
    owner: str
    message: str
    end_line: int
    end_column: int


def order_of(diagnostic: Diagnostic) -> FindingOrder:
    site = diagnostic.site
    return FindingOrder(
        path=site.path,
        line=site.line,
        column=site.column,
        rule=diagnostic.rule,
        owner=diagnostic.owner,
        message=diagnostic.message,
        end_line=site.end_line,
        end_column=site.end_column,
    )


def described(diagnostic: Diagnostic) -> str:
    if diagnostic.owner:
        return f"{diagnostic.owner}: {diagnostic.message}"
    return diagnostic.message


def exception_site(
    diagnostic: Diagnostic,
    *,
    project: PurePosixPath,
) -> stale.Finding:
    return stale.Finding(
        path=diagnostic.site.path.relative_to(project),
        rule=diagnostic.rule,
        item=item_at(diagnostic.owner.split("::"))
        if diagnostic.owner
        else item_at(()),
    )


def outcome(
    exceptions: Exceptions,
    /,
    *,
    diagnostics: Iterable[Diagnostic],
    project: PurePosixPath,
    rules: Iterable[str],
) -> Outcome:
    found = FrozenList.of(
        (diagnostic, exception_site(diagnostic, project=project))
        for diagnostic in diagnostics
    )
    active = FrozenOrderedSet.of(rules)
    return stale.reported(
        (
            Finding(
                rule=diagnostic.rule,
                message=described(diagnostic),
                path=site.path,
                line=diagnostic.site.line,
            )
            for diagnostic, site in found
            if not exceptions.covers(site.rule, path=site.path, item=site.item)
        ),
        stale=stale.stale_exceptions(
            (entry for entry in exceptions.entries if entry.rule in active),
            found=(site for _, site in found),
        ),
    )
