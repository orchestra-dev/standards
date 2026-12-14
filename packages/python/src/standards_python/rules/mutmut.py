from dataclasses import field
from difflib import SequenceMatcher
from pathlib import PurePosixPath
from typing import Final, final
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


@final
@record
class MutmutMetadata:
    exit_code_by_key: Mapping[str, int | None]
    durations_by_key: Mapping[str, float] = field(
        default_factory=FrozenOrderedDict[str, float]
    )


@final
@record
class MutationChange:
    before: str
    after: str
    line: int
    column: int


def mutation_order(item: tuple[str, MutationChange]) -> tuple[tuple[int, int], int]:
    key, change = item
    _, _, number = key.rpartition(NUMBERED)
    return (change.line, change.column), int(number)


def mutation_candidates(
    definition: Definition,
    *,
    changes: Mapping[str, MutationChange],
) -> FrozenList[Candidate]:
    prefix = mutant_prefix(definition)
    matched = (
        (key, change)
        for key, change in changes.items()
        if prefix is not None and key.startswith(prefix)
    )
    return FrozenList(
        Candidate(
            key=key,
            scope=definition.scope,
            replaced=change.before,
            replacement=change.after,
        )
        for key, change in sorted(matched, key=mutation_order)
    )


def mutant_metadata(path: str) -> str:
    return f"mutants/{path}.meta"


def mutant_changes(path: str) -> str:
    return f"mutants/{path}.changes"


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
