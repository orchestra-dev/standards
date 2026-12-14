from dataclasses import field
from difflib import SequenceMatcher
from itertools import takewhile
from operator import eq
from pathlib import PurePosixPath
from typing import Final, NamedTuple, final
lazy from collections.abc import Mapping, Sequence

from checks.base import values
from checks.base.imports import source
from checks.base.mutation import Candidate, Fate, Tally, tallied
from checks.base.values import Outcome
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.plan.declaration import Definition

KILLED: Final = "killed"


CLASS_SEPARATOR: Final = "\u01c1"
NUMBERED: Final = "__mutmut_"


def mangled(name: Sequence[str]) -> str | None:
    match name:
        case [definition]:
            return f"x_{definition}"
        case [owner, method]:
            return f"x{CLASS_SEPARATOR}{owner}{CLASS_SEPARATOR}{method}"
        case _:
            return None


def mutant_prefix(definition: Definition) -> str | None:
    found = mangled(definition.name)
    return (
        f"{source(definition.path).module}.{found}{NUMBERED}"
        if found is not None
        else None
    )


def mutant_patterns(definitions: Sequence[Definition]) -> FrozenList[str]:
    return FrozenList(
        f"{prefix}*"
        for definition in definitions
        if (prefix := mutant_prefix(definition)) is not None
    )


class SourceSpan(NamedTuple):
    start_line: int
    start_column: int
    end_line: int
    end_column: int


@final
@record
class MutmutMetadata:
    exit_code_by_key: Mapping[str, int | None]
    source_span_by_key: Mapping[str, SourceSpan] = field(
        default_factory=FrozenOrderedDict[str, SourceSpan]
    )
    durations_by_key: Mapping[str, float] = field(
        default_factory=FrozenOrderedDict[str, float]
    )


def source_span(text: Sequence[str], span: SourceSpan) -> str:
    if not 1 <= span.start_line <= span.end_line <= len(text):
        return ""
    match text[span.start_line - 1 : span.end_line]:
        case [only]:
            return only[span.start_column : span.end_column]
        case [first, *middle, last]:
            return "".join((
                first[span.start_column :],
                *middle,
                last[: span.end_column],
            ))
        case _:
            return ""


def prefix_length(text: str, *, matching: str) -> int:
    return sum(takewhile(bool, map(eq, text, matching, strict=False)))


def replacement_text(diff: str, *, replaced: str) -> str | None:
    old = diff_side(diff, marker="-", layout=True)
    new = diff_side(diff, marker="+", layout=True)
    prefix = prefix_length(old, matching=new)
    suffix = prefix_length(old[prefix:][::-1], matching=new[prefix:][::-1])
    old_end = len(old) - suffix
    removed = old[prefix:old_end]
    inserted = new[prefix : len(new) - suffix]

    def matches(start: int) -> bool:
        return (
            replaced.startswith(removed, start)
            and old[:prefix].endswith(replaced[:start])
            and old[old_end:].startswith(replaced[start + len(removed) :])
        )

    match FrozenList(
        start
        for start in range(len(replaced) - len(removed) + 1)
        if matches(start)
    ):
        case [start]:
            return (
                replaced[:start] + inserted + replaced[start + len(removed) :]
            )
        case _:
            return None


def mutation_order(item: tuple[str, SourceSpan]) -> tuple[SourceSpan, int]:
    key, span = item
    _, _, number = key.rpartition(NUMBERED)
    return span, int(number)


def mutation_candidates(
    definition: Definition,
    *,
    metadata: MutmutMetadata,
    text: str,
    diffs: Mapping[str, str],
) -> FrozenList[Candidate]:
    prefix = mutant_prefix(definition)
    if prefix is None:
        return FrozenList()
    lines = text.splitlines(keepends=True)
    spans = (
        (key, span)
        for key, span in metadata.source_span_by_key.items()
        if key.startswith(prefix)
    )

    def candidate(key: str, *, span: SourceSpan) -> Candidate | None:
        diff = diffs.get(key)
        if not diff or not (replaced := source_span(lines, span)):
            return None
        replacement = replacement_text(diff, replaced=replaced)
        return (
            Candidate(
                key=key,
                scope=definition.scope,
                replaced=replaced,
                replacement=replacement,
            )
            if replacement is not None
            else None
        )

    return FrozenList(
        found
        for key, span in sorted(spans, key=mutation_order)
        if (found := candidate(key, span=span)) is not None
    )


def mutant_metadata(path: str) -> str:
    return f"mutants/{path}.meta"


def mutant_diffs(path: str) -> str:
    return f"mutants/{path}.diffs"


STATUS_BY_EXIT_CODE: Final[FrozenOrderedDict[int | None, str]] = (
    FrozenOrderedDict({
        1: KILLED,
        3: "pytest error",
        0: "survived",
        5: "no tests",
        2: "check was interrupted by user",
        None: "not checked",
        33: "no tests",
        34: "skipped",
        35: "suspicious",
        36: "timeout",
        37: "caught by type check",
        -24: "timeout",
        24: "timeout",
        152: "timeout",
        255: "timeout",
        -11: "segfault",
        -9: "segfault",
    })
)
FATE_BY_STATUS: Final[FrozenOrderedDict[str, Fate]] = FrozenOrderedDict({
    KILLED: "killed",
    "caught by type check": "killed",
    "survived": "survived",
    "no tests": "uncovered",
})
INCOMPLETE: Final = FrozenOrderedSet((
    "pytest error",
    "not checked",
    "check was interrupted by user",
    "skipped",
    "timeout",
    "segfault",
    "suspicious",
))

TEXT: Final = FrozenOrderedSet(("STRING", "FSTRING_MIDDLE", "TSTRING_MIDDLE"))
LAYOUT: Final = FrozenOrderedSet(("NL", "NEWLINE", "COMMENT", "ENDMARKER"))


def status_of(code: int | None) -> str:
    return STATUS_BY_EXIT_CODE.get(code, "suspicious")


@final
@record
class Lexeme:
    kind: str
    text: str


def diff_side(diff: str, *, marker: str, layout: bool = False) -> str:
    lines = (
        line[1:] for line in diff.splitlines()[2:] if line[:1] in {" ", marker}
    )
    return "".join(f"{line if layout else line.lstrip()}\n" for line in lines)


def code(lexemes: Sequence[Lexeme]) -> FrozenList[Lexeme]:
    return FrozenList(lexeme for lexeme in lexemes if lexeme.kind not in LAYOUT)


def rewords(before: Sequence[Lexeme], *, after: Sequence[Lexeme]) -> bool:
    old, new = code(before), code(after)
    changes = FrozenList(
        (tag, (*old[i1:i2], *new[j1:j2]))
        for tag, i1, i2, j1, j2 in SequenceMatcher(
            None,
            old,
            new,
            autojunk=False,
        ).get_opcodes()
        if tag != "equal"
    )
    return bool(changes) and all(
        tag == "replace" and all(lexeme.kind in TEXT for lexeme in lexemes)
        for tag, lexemes in changes
    )


@final
@record
class MutmutResult:
    key: str
    status: str
    reworded: bool = False

    def text(self) -> str:
        return f"{self.key}: {self.status}"

    def incomplete(self) -> bool:
        return not self.reworded and self.status in INCOMPLETE

    def fate(self) -> Fate | None:
        return None if self.reworded else FATE_BY_STATUS.get(self.status)

    def missed(self) -> bool:
        return self.incomplete() or self.fate() in {"survived", "uncovered"}


@final
@record
class MutmutRun:
    metadata: Mapping[str, Result[MutmutMetadata, Malformed]]
    reworded: FrozenOrderedSet[str] = field(
        default_factory=FrozenOrderedSet[str],
    )


def function_results(
    codes: Mapping[str, int | None],
    *,
    definition: Definition,
    reworded: OrderedSet[str],
) -> FrozenList[MutmutResult]:
    prefix = mutant_prefix(definition)
    return FrozenList(
        MutmutResult(key=key, status=status_of(code), reworded=key in reworded)
        for key, code in codes.items()
        if prefix is not None and key.startswith(prefix)
    )


@final
@record
class FunctionScore:
    definition: Definition
    tally: Tally
    missed: FrozenList[MutmutResult]

    def unjudged(self) -> FrozenList[MutmutResult]:
        return FrozenList(
            result for result in self.missed if result.incomplete()
        )

    def passes(self) -> bool:
        return not self.unjudged()

    def line(self) -> str:
        return f"{self.definition.scope}: {self.tally.text()}"


def function_score(
    results: Sequence[MutmutResult],
    *,
    definition: Definition,
) -> FunctionScore:
    return FunctionScore(
        definition=definition,
        tally=tallied(
            FrozenList(fate for result in results if (fate := result.fate())),
        ),
        missed=FrozenList(result for result in results if result.missed()),
    )


def judge_mutmut(
    ran: MutmutRun,
    *,
    definitions: Sequence[Definition],
) -> Result[FrozenList[FunctionScore], Malformed]:
    paths = FrozenOrderedSet(definition.path for definition in definitions)
    found = collected(
        Ok(data.value) if isinstance(data, Ok) else Err(data.error)
        for path in paths
        if (data := ran.metadata.get(mutant_metadata(path))) is not None
    )
    if isinstance(found, Err):
        return Err(found.error)
    codes = FrozenOrderedDict(
        (key, code)
        for data in found.value
        for key, code in data.exit_code_by_key.items()
    )
    return Ok(
        FrozenList(
            function_score(
                function_results(
                    codes,
                    definition=definition,
                    reworded=ran.reworded,
                ),
                definition=definition,
            )
            for definition in definitions
        ),
    )


def mutant_finding(
    result: MutmutResult,
    *,
    definition: Definition,
) -> values.Finding:
    return values.Finding(
        rule="mutation",
        message=result.text(),
        path=PurePosixPath(definition.path),
        line=definition.first,
    )


def failing_findings(score: FunctionScore) -> FrozenList[values.Finding]:
    return FrozenList(
        mutant_finding(result, definition=score.definition)
        for result in score.unjudged()
    )


def mutmut_outcome(scores: Sequence[FunctionScore]) -> Outcome:
    return Outcome(
        survivors=FrozenOrderedDict(
            (score.definition.scope, score.tally.survived)
            for score in scores
            if score.passes()
        ),
        lines=FrozenList((
            *(score.line() for score in scores),
            *(result.text() for score in scores for result in score.missed),
        )),
        status=int(not all(score.passes() for score in scores)),
        findings=FrozenList(
            finding for score in scores for finding in failing_findings(score)
        ),
    )


def function_findings(
    scores: Sequence[FunctionScore],
) -> FrozenOrderedDict[str, FrozenList[values.Finding]]:
    return FrozenOrderedDict(
        (score.definition.scope, failing_findings(score)) for score in scores
    )


def passing_functions(scores: Sequence[FunctionScore]) -> FrozenList[str]:
    return FrozenList(
        score.definition.scope for score in scores if score.passes()
    )
