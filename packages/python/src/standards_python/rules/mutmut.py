from dataclasses import field
from difflib import SequenceMatcher
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from checks.base import values
from checks.base.exceptions import MUTATION, ExceptionEntry, Exceptions
from checks.base.imports import source
from checks.base.items import UNNAMED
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

from standards_python.rules.source import stale_entries, stale_finding

KILLED: Final = "killed"


def mutant_names(module: str) -> FrozenList[str]:
    dotted = source(module).module
    return FrozenList((f"{dotted}.x_", f"{dotted}.x\u01c1"))


def mutant_patterns(modules: Sequence[str]) -> FrozenList[str]:
    return FrozenList(
        f"{name}*" for module in modules for name in mutant_names(module)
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


def module_results(
    codes: Mapping[str, int | None], *, reworded: OrderedSet[str]
) -> FrozenList[MutmutResult]:
    return FrozenList(
        MutmutResult(key=key, status=status_of(code), reworded=key in reworded)
        for key, code in codes.items()
    )


@final
@record
class ModuleScore:
    path: PurePosixPath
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
        return f"{self.path.as_posix()}: {self.tally.text()}{excused}"


def module_score(
    results: Sequence[MutmutResult], *, path: str, excepted: bool
) -> ModuleScore:
    return ModuleScore(
        path=PurePosixPath(path),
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
    scores: FrozenList[ModuleScore]
    stale: FrozenList[StaleMutation]


def judge_mutmut(
    ran: MutmutRun, *, paths: Sequence[str], exceptions: Exceptions
) -> Result[MutmutJudgement, Malformed]:
    found = collected(
        Ok((path, data.value)) if isinstance(data, Ok) else Err(data.error)
        for path in paths
        if (data := ran.metadata.get(mutant_metadata(path))) is not None
    )
    if isinstance(found, Err):
        return Err(found.error)
    metadata = FrozenOrderedDict(
        (path, data.exit_code_by_key) for path, data in found.value
    )
    scores = FrozenList(
        module_score(
            module_results(codes, reworded=ran.reworded),
            path=path,
            excepted=exceptions.covers(MUTATION, path=path, item=UNNAMED),
        )
        for path, codes in metadata.items()
    )
    unchecked = FrozenList((
        *(
            path
            for path in paths
            if path not in metadata
            or f"Unsupported syntax in {path} (" in ran.log
        ),
        *(
            score.path.as_posix()
            for score in scores
            if any(result.incomplete() for result in score.missed)
        ),
    ))
    evidence = FrozenList(
        Finding(path=score.path.as_posix(), rule=MUTATION, item=UNNAMED)
        for score in scores
        if not score.tally.passes()
    )
    return Ok(
        MutmutJudgement(
            scores=scores,
            stale=FrozenList(
                StaleMutation(
                    finding=stale_finding(MUTATION, issue=issue), entry=entry
                )
                for entry in stale_entries(
                    MUTATION, paths=FrozenList(metadata), exceptions=exceptions
                )
                for issue in stale_exceptions(
                    (entry,), found=evidence, unchecked=unchecked
                )
            ),
        )
    )


def mutant_finding(
    result: MutmutResult, *, path: PurePosixPath
) -> values.Finding:
    return values.Finding(
        rule=MUTATION,
        message=result.text(),
        path=PurePosixPath(path.as_posix()),
    )


def mutmut_outcome(judged: MutmutJudgement) -> Outcome:
    missed = FrozenList(
        (result, score.path)
        for score in judged.scores
        for result in score.missed
    )
    return Outcome(
        lines=FrozenList((
            *(score.line() for score in judged.scores),
            *(result.text() for result, _ in missed),
            *(stale.finding.message for stale in judged.stale),
        )),
        status=int(
            bool(judged.stale)
            or not all(score.passes() for score in judged.scores)
        ),
        findings=FrozenList((
            *(mutant_finding(result, path=path) for result, path in missed),
            *(stale.finding for stale in judged.stale),
        )),
    )


def owners(
    judged: MutmutJudgement, *, modules: Sequence[str]
) -> FrozenList[tuple[values.Finding, FrozenList[str]]]:
    return FrozenList((
        *(
            (
                mutant_finding(result, path=score.path),
                FrozenList((score.path.as_posix(),)),
            )
            for score in judged.scores
            for result in score.missed
        ),
        *(
            (
                stale.finding,
                FrozenList(
                    path
                    for path in modules
                    if stale.entry.path.matches(PurePosixPath(path))
                ),
            )
            for stale in judged.stale
        ),
    ))


def module_findings(
    judged: MutmutJudgement, *, modules: Sequence[str]
) -> FrozenOrderedDict[str, FrozenList[values.Finding]]:
    owned = owners(judged, modules=modules)
    return FrozenOrderedDict(
        (
            module,
            FrozenList(finding for finding, paths in owned if module in paths),
        )
        for module in modules
    )


def passing_modules(
    judged: MutmutJudgement, *, modules: Sequence[str]
) -> FrozenList[str]:
    failing = FrozenOrderedSet((
        *(
            score.path.as_posix()
            for score in judged.scores
            if not score.passes()
        ),
        *(
            path
            for stale in judged.stale
            for path in modules
            if stale.entry.path.matches(PurePosixPath(path))
        ),
    ))
    return FrozenList(module for module in modules if module not in failing)
