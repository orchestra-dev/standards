from enum import Enum
from pathlib import PurePosixPath
from typing import Final, Literal, final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import FLAKY, Exceptions, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.mutation import Fate, Tally, fate_tally
from checks.base.stale import issue_line, stale_exceptions
from checks.base.values import Finding, Outcome, summarized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import tallied
from std.record import field, record
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from checks.base.markup import XmlElement

GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(FLAKY): Guided(
        note=(
            "make each test pass on its first run: pass in the clock, the seed"
            " and the ordering it depends on, and wait on events, not on time"
        ),
        topic=Topic.TESTS,
    ),
})
FLAKY_RUNS: Final = FrozenOrderedSet("flakyFailure", "flakyError")
TEST_OUTCOMES: Final = FrozenOrderedDict.of({
    "failure": "nextest:failure",
    "error": "nextest:error",
    **FrozenOrderedDict.of_pairs((run, "nextest:flaky") for run in FLAKY_RUNS),
})
UNFINISHED: Final = FrozenOrderedSet[str]("failure", "error", "skipped")
RETRIES: Final = FrozenOrderedSet[str](
    "flakyFailure", "flakyError", "rerunFailure", "rerunError"
)
MUTATION_FATES: Final[FrozenOrderedDict[str, Fate]] = FrozenOrderedDict.of({
    "CaughtMutant": "killed",
    "Timeout": "uncovered",
    "MissedMutant": "survived",
})


@final
@record
class FilterMatch:
    status: Literal["matches", "mismatch"]


@final
@record
class TestSuite:
    status: str
    testcases: FrozenOrderedDict[str, FilterMatch]


@final
@record
class NextestList:
    suites: FrozenOrderedDict[str, TestSuite]


def no_retry_needed(
    report: NextestList,
    *,
    finished: OrderedSet[tuple[str, str]],
    retried: OrderedSet[tuple[str, str]],
) -> bool:
    suites = report.suites
    if any(suite.status != "listed" for suite in suites.values()):
        return False
    matched = FrozenOrderedSet.of(
        (binary, test)
        for binary, suite in suites.items()
        for test, details in suite.testcases.items()
        if details.status == "matches"
    )
    return matched <= finished and not (matched & retried)


def junit_cases(report: XmlElement) -> Iterator[tuple[str, XmlElement]]:
    return (
        (suite.attribute("name"), case)
        for suite in report.children
        if suite.tag == "testsuite"
        for case in suite.children
        if case.tag == "testcase"
    )


class NextestStability(Enum):
    STABLE = "stable"
    FLAKY = "flaky"


@final
@record
class NextestRun:
    findings: FrozenList[Finding] = field(default_factory=FrozenList)
    stability: NextestStability = NextestStability.STABLE


@final
@record
class Ended:
    outcome: XmlElement
    rule: str


def first_outcome(case: XmlElement) -> Ended | None:
    return next(
        (
            Ended(outcome=child, rule=rule)
            for child in case.children
            if (rule := TEST_OUTCOMES.get(child.tag)) is not None
        ),
        None,
    )


def case_finding(binary: str, *, case: XmlElement, ended: Ended) -> Finding:
    attributes = ended.outcome.attributes
    message = attributes.get("message", attributes.get("type", ""))
    return Finding(
        rule=ended.rule,
        message=f"{binary} {case.attribute('name')}: {message}",
    )


def nextest_run(report: XmlElement) -> NextestRun:
    outcomes = FrozenList.of(
        (binary, case, ended)
        for binary, case in junit_cases(report)
        if (ended := first_outcome(case)) is not None
    )
    return NextestRun(
        findings=FrozenList.of(
            case_finding(binary, case=case, ended=ended)
            for binary, case, ended in outcomes
        ),
        stability=NextestStability.FLAKY
        if any(ended.outcome.tag in FLAKY_RUNS for _, _, ended in outcomes)
        else NextestStability.STABLE,
    )


def ran_with(case: XmlElement, *, tags: OrderedSet[str]) -> bool:
    return any(child.tag in tags for child in case.children)


@do
def flaky_run(
    report: XmlElement,
    *,
    listings: OrderedMapping[str, Result[NextestList, Malformed]],
    exceptions: Exceptions,
) -> Steps[Outcome, Malformed]:
    listed = yield from collected(
        Err(listing.error)
        if isinstance(listing, Err)
        else Ok((glob, listing.value))
        for glob, listing in listings.items()
    )
    cases = FrozenList.of(junit_cases(report))
    finished = FrozenOrderedSet.of(
        (binary, case.attribute("name"))
        for binary, case in cases
        if not ran_with(case, tags=UNFINISHED)
    )
    retried = FrozenOrderedSet.of(
        (binary, case.attribute("name"))
        for binary, case in cases
        if ran_with(case, tags=RETRIES)
    )
    stale = FrozenOrderedSet.of(
        glob
        for glob, listing in listed
        if no_retry_needed(listing, finished=finished, retried=retried)
    )
    issues = stale_exceptions(
        FrozenList.of(
            entry
            for entry in exceptions.entries
            if entry.rule == FLAKY and str(entry.path) in stale
        ),
    )
    lines = FrozenList.of(map(issue_line, issues))
    return summarized(lines)


@final
@record
class Position:
    line: int


@final
@record
class Span:
    start: Position


@final
@record
class Mutant:
    file: PurePosixPath
    name: str
    package: str
    span: Span | None = None
    function: str | None = None


type Summary = Literal[
    "Success",
    "Failure",
    "MissedMutant",
    "CaughtMutant",
    "Timeout",
    "Unviable",
]


@final
@record
class Trial:
    mutant: Mutant | None
    summary: Summary


@final
@record
class MutationReport:
    outcomes: FrozenList[Trial]


@final
@record
class MutantsRun:
    mutants: Result[FrozenList[Mutant], Malformed]
    outcomes: Result[MutationReport, Malformed] | None = None


def mutation_trials(
    discovered: OrderedSequence[Mutant],
    *,
    report: MutationReport,
) -> FrozenList[tuple[Mutant, Summary]] | None:
    trials: FrozenList[tuple[Mutant, Summary]] = FrozenList.of(
        (trial.mutant, trial.summary)
        for trial in report.outcomes
        if trial.mutant is not None
    )
    planned = FrozenOrderedSet.of(discovered)
    completed = FrozenOrderedSet.of(item for item, _ in trials)
    baselines = FrozenList.of(
        trial.summary for trial in report.outcomes if trial.mutant is None
    )
    if (
        len(planned) != len(discovered)
        or len(completed) != len(trials)
        or planned ^ completed
        or baselines not in {(), ("Success",)}
        or any(summary in {"Failure", "Success"} for _, summary in trials)
    ):
        return None
    return trials


def package_scores(
    trials: OrderedSequence[tuple[Mutant, str]],
) -> Iterator[tuple[str, Tally]]:
    packages = FrozenOrderedSet.of(item.package for item, _ in trials)
    return (
        (
            package,
            fate_tally(
                FrozenList.of(
                    fate
                    for item, summary in trials
                    if item.package == package
                    and (fate := MUTATION_FATES.get(summary))
                ),
            ),
        )
        for package in packages
    )


def function_survivors(
    trials: Iterable[tuple[Mutant, Summary]],
) -> Iterator[tuple[str, int]]:
    named = FrozenList.of(
        (f"{item.file}::{item.function}", summary)
        for item, summary in trials
        if item.function
    )
    timed_out = FrozenOrderedSet.of(
        name for name, summary in named if summary == "Timeout"
    )
    completed = (
        FrozenOrderedSet.of(
            name
            for name, summary in named
            if summary in {"CaughtMutant", "MissedMutant"}
        )
        - timed_out
    )
    counts = (
        name for name, summary in named if summary == "MissedMutant"
    ) ^ tallied()
    return ((name, counts.get(name, 0)) for name in completed)


@do
def mutation_run(ran: MutantsRun) -> Steps[Outcome, Malformed]:
    mutants = yield from ran.mutants
    report = (
        (yield from ran.outcomes)
        if ran.outcomes is not None
        else MutationReport(outcomes=FrozenList())
    )
    trials = mutation_trials(mutants, report=report)
    if trials is None:
        return summarized(
            FrozenList(
                "cargo-mutants did not report a complete mutation run; fix: review the tool log"
            ),
        )
    return Outcome(
        survivors=FrozenOrderedDict.of_pairs(function_survivors(trials)),
        status=int(any(summary == "Timeout" for _, summary in trials)),
        lines=FrozenList(
            *(
                f"{package}: {tally.text()}"
                for package, tally in package_scores(trials)
            ),
            *(
                f"{item.file}: {item.name}: missed"
                for item, summary in trials
                if summary == "MissedMutant"
            ),
        ),
    )
