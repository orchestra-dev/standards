from dataclasses import field
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable

from checks.base import values
from checks.base.imports import source
from checks.base.mutation import Candidate, Fate, Tally, tallied
from checks.base.values import Outcome
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.collections import ReadableMapping
lazy from checks.plan.declaration import Definition

KILLED: Final = "killed"
KILLED_BY_TYPES: Final = 37
TYPES_STATUS: Final = "killed by types"


CLASS_SEPARATOR: Final = "\u01c1"
NUMBERED: Final = "__mutmut_"


def mangled(name: OrderedSequence[str]) -> str | None:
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


def mutant_patterns(definitions: Iterable[Definition]) -> FrozenList[str]:
    return FrozenList(
        f"{prefix}*"
        for definition in definitions
        if (prefix := mutant_prefix(definition)) is not None
    )


@final
@record
class MutmutMetadata:
    exit_code_by_key: FrozenOrderedDict[str, int | None]
    durations_by_key: FrozenOrderedDict[str, float] = field(
        default_factory=FrozenOrderedDict[str, float]
    )


@final
@record
class MutationChange:
    before: str
    after: str
    line: int
    column: int


def mutation_order(
    item: tuple[str, MutationChange],
) -> tuple[tuple[int, int], int]:
    key, change = item
    _, _, number = key.rpartition(NUMBERED)
    return (change.line, change.column), int(number)


def mutation_candidates(
    definition: Definition,
    *,
    changes: OrderedMapping[str, MutationChange],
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
    FrozenOrderedDict.of({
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
        KILLED_BY_TYPES: TYPES_STATUS,
        -24: "timeout",
        24: "timeout",
        152: "timeout",
        255: "timeout",
        -11: "segfault",
        -9: "segfault",
    })
)
FATE_BY_STATUS: Final[FrozenOrderedDict[str, Fate]] = FrozenOrderedDict.of({
    KILLED: "killed",
    TYPES_STATUS: "killed",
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


def status_of(code: int | None) -> str:
    return STATUS_BY_EXIT_CODE.get(code, "suspicious")


@final
@record
class MutmutResult:
    key: str
    status: str

    def text(self) -> str:
        return f"{self.key}: {self.status}"

    def incomplete(self) -> bool:
        return self.status in INCOMPLETE

    def fate(self) -> Fate | None:
        return FATE_BY_STATUS.get(self.status)

    def missed(self) -> bool:
        return self.incomplete() or self.fate() in {"survived", "uncovered"}


@final
@record
class MutmutRun:
    metadata: FrozenOrderedDict[str, Result[MutmutMetadata, Malformed]]


def function_results(
    codes: ReadableMapping[str, int | None],
    *,
    definition: Definition,
) -> FrozenList[MutmutResult]:
    prefix = mutant_prefix(definition)
    return FrozenList(
        MutmutResult(key=key, status=status_of(code))
        for key, code in codes.items()
        if prefix is not None and key.startswith(prefix)
    )


@final
@record
class FunctionScore:
    definition: Definition
    tally: Tally
    missed: FrozenList[MutmutResult]
    killed_by_types: int = 0

    def unjudged(self) -> FrozenList[MutmutResult]:
        return FrozenList(
            result for result in self.missed if result.incomplete()
        )

    def passes(self) -> bool:
        return not self.unjudged()

    def line(self) -> str:
        typed = (
            f" ({self.killed_by_types} killed by types)"
            if self.killed_by_types
            else ""
        )
        return f"{self.definition.scope}: {self.tally.text()}{typed}"


def function_score(
    results: OrderedSequence[MutmutResult],
    *,
    definition: Definition,
) -> FunctionScore:
    return FunctionScore(
        definition=definition,
        tally=tallied(
            FrozenList(fate for result in results if (fate := result.fate())),
        ),
        missed=FrozenList(result for result in results if result.missed()),
        killed_by_types=sum(
            result.status == TYPES_STATUS for result in results
        ),
    )


def judge_mutmut(
    ran: MutmutRun,
    *,
    definitions: Iterable[Definition],
) -> Result[FrozenList[FunctionScore], Malformed]:
    ordered = FrozenList(definitions)
    paths = FrozenOrderedSet(definition.path for definition in ordered)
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
                ),
                definition=definition,
            )
            for definition in ordered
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


def mutmut_outcome(scores: OrderedSequence[FunctionScore]) -> Outcome:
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
    scores: OrderedSequence[FunctionScore],
) -> FrozenOrderedDict[str, FrozenList[values.Finding]]:
    return FrozenOrderedDict(
        (score.definition.scope, failing_findings(score)) for score in scores
    )


def passing_functions(scores: Iterable[FunctionScore]) -> FrozenList[str]:
    return FrozenList(
        score.definition.scope for score in scores if score.passes()
    )
