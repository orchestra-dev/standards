from dataclasses import field, replace
from difflib import SequenceMatcher
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from checks.base import values
from checks.base.exceptions import MUTATION, ExceptionEntry, Exceptions
from checks.base.imports import source
from checks.base.items import item_at
from checks.base.mutation import Fate, Tally, tallied
from checks.base.stale import Finding, stale_exceptions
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
lazy from checks.base.items import FindingItem
lazy from checks.plan.declaration import Definition

from standards_python.rules.source import stale_entries, stale_finding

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


def mutant_metadata(path: str) -> str:
    return f"mutants/{path}.meta"


def mutant_diffs(path: str) -> str:
    return f"mutants/{path}.diffs"


STATUS_BY_EXIT_CODE: Final[FrozenOrderedDict[int | None, str]] = (
    FrozenOrderedDict({
        1: KILLED,
        3: KILLED,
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
    "timeout": "killed",
    "segfault": "killed",
    "caught by type check": "killed",
    "survived": "survived",
    "suspicious": "survived",
    "no tests": "uncovered",
})
INCOMPLETE: Final = FrozenOrderedSet((
    "not checked",
    "check was interrupted by user",
    "skipped",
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


def diff_side(diff: str, *, marker: str) -> str:
    return "".join(
        f"{line[1:].lstrip()}\n"
        for line in diff.splitlines()[2:]
        if line[:1] in {" ", marker}
    )


def code(lexemes: Sequence[Lexeme]) -> FrozenList[Lexeme]:
    return FrozenList(lexeme for lexeme in lexemes if lexeme.kind not in LAYOUT)


def rewords(before: Sequence[Lexeme], *, after: Sequence[Lexeme]) -> bool:
    old, new = code(before), code(after)
    changes = FrozenList(
        (tag, (*old[i1:i2], *new[j1:j2]))
        for tag, i1, i2, j1, j2 in SequenceMatcher(
            None, old, new, autojunk=False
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
        return self.status in INCOMPLETE

    def fate(self) -> Fate | None:
        return None if self.reworded else FATE_BY_STATUS.get(self.status)

    def missed(self) -> bool:
        return self.incomplete() or self.fate() in {"survived", "uncovered"}


@final
@record
class MutmutRun:
    log: str
    metadata: Mapping[str, Result[MutmutMetadata, Malformed]]
    reworded: FrozenOrderedSet[str] = field(
        default_factory=FrozenOrderedSet[str]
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
    excepted: bool = False

    def scored(self) -> bool:
        return self.tally.passes() and not any(
            result.incomplete() for result in self.missed
        )

    def passes(self) -> bool:
        return self.excepted or self.scored()

    def line(self) -> str:
        excused = "; a mutation exception excuses it" if self.excepted else ""
        return f"{self.definition.scope}: {self.tally.text()}{excused}"

    def item(self) -> FindingItem:
        return item_at(self.definition.name)


def function_score(
    results: Sequence[MutmutResult], *, definition: Definition, excepted: bool
) -> FunctionScore:
    return FunctionScore(
        definition=definition,
        tally=tallied(
            FrozenList(fate for result in results if (fate := result.fate()))
        ),
        missed=FrozenList(result for result in results if result.missed()),
        excepted=excepted,
    )


@final
@record
class StaleMutation:
    finding: values.Finding
    entry: ExceptionEntry


@final
@record
class MutmutJudgement:
    scores: FrozenList[FunctionScore]
    stale: FrozenList[StaleMutation]


def ran_names(
    entry: ExceptionEntry, *, definitions: Sequence[Definition]
) -> FrozenList[str]:
    ran = FrozenOrderedSet(
        definition.dotted()
        for definition in definitions
        if entry.path.matches(PurePosixPath(definition.path))
    )
    return FrozenList(name for name in entry.names if name in ran)


def judged_entries(
    entries: Sequence[ExceptionEntry], *, definitions: Sequence[Definition]
) -> FrozenList[ExceptionEntry]:
    return FrozenList(
        replace(entry, names=names)
        for entry in entries
        if (names := ran_names(entry, definitions=definitions))
    )


def stale_of(
    scores: Sequence[FunctionScore],
    *,
    exceptions: Exceptions,
    unchecked: Sequence[str],
) -> FrozenList[StaleMutation]:
    definitions = FrozenList(score.definition for score in scores)
    evidence = FrozenList(
        Finding(path=score.definition.path, rule=MUTATION, item=score.item())
        for score in scores
        if not score.scored()
    )
    return FrozenList(
        StaleMutation(finding=stale_finding(MUTATION, issue=issue), entry=entry)
        for entry in judged_entries(
            stale_entries(
                MUTATION,
                paths=FrozenList(definition.path for definition in definitions),
                exceptions=exceptions,
            ),
            definitions=definitions,
        )
        for issue in stale_exceptions(
            (entry,), found=evidence, unchecked=unchecked
        )
    )


def unchecked_path(
    path: str, *, ran: MutmutRun, scores: Sequence[FunctionScore]
) -> bool:
    return (
        mutant_metadata(path) not in ran.metadata
        or f"Unsupported syntax in {path} (" in ran.log
        or any(
            result.incomplete()
            for score in scores
            if score.definition.path == path
            for result in score.missed
        )
    )


def judge_mutmut(
    ran: MutmutRun, *, definitions: Sequence[Definition], exceptions: Exceptions
) -> Result[MutmutJudgement, Malformed]:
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
    scores = FrozenList(
        function_score(
            function_results(
                codes, definition=definition, reworded=ran.reworded
            ),
            definition=definition,
            excepted=exceptions.covers(
                MUTATION, path=definition.path, item=item_at(definition.name)
            ),
        )
        for definition in definitions
    )
    unchecked = FrozenList(
        path for path in paths if unchecked_path(path, ran=ran, scores=scores)
    )
    return Ok(
        MutmutJudgement(
            scores=scores,
            stale=stale_of(scores, exceptions=exceptions, unchecked=unchecked),
        )
    )


def mutant_finding(
    result: MutmutResult, *, definition: Definition
) -> values.Finding:
    return values.Finding(
        rule=MUTATION,
        message=result.text(),
        path=PurePosixPath(definition.path),
        line=definition.first,
    )


def failing_findings(score: FunctionScore) -> FrozenList[values.Finding]:
    if score.passes():
        return FrozenList()
    return FrozenList(
        mutant_finding(result, definition=score.definition)
        for result in score.missed
    )


def mutmut_outcome(judged: MutmutJudgement) -> Outcome:
    return Outcome(
        lines=FrozenList((
            *(score.line() for score in judged.scores),
            *(
                result.text()
                for score in judged.scores
                for result in score.missed
            ),
            *(stale.finding.message for stale in judged.stale),
        )),
        status=int(
            bool(judged.stale)
            or not all(score.passes() for score in judged.scores)
        ),
        findings=FrozenList((
            *(
                finding
                for score in judged.scores
                for finding in failing_findings(score)
            ),
            *(stale.finding for stale in judged.stale),
        )),
    )


def function_findings(
    judged: MutmutJudgement,
) -> FrozenOrderedDict[str, FrozenList[values.Finding]]:
    return FrozenOrderedDict(
        (score.definition.scope, failing_findings(score))
        for score in judged.scores
    )


def passing_functions(judged: MutmutJudgement) -> FrozenList[str]:
    if judged.stale:
        return FrozenList()
    return FrozenList(
        score.definition.scope for score in judged.scores if score.passes()
    )
