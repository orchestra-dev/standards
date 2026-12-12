from collections.abc import Mapping
from dataclasses import field, replace
from pathlib import PurePosixPath
from typing import Final, Literal, final
lazy from collections.abc import Sequence

from checks.base.exceptions import FLAKY, MUTATION, Exceptions, RuleId
from checks.base.globs import Glob
from checks.base.guidance import Guided, Topic
from checks.base.mutation import Fate, Tally, tallied
from checks.base.stale import issue_line, stale_exceptions, stale_finding
from checks.base.values import Finding, Outcome, summarized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.markup import XmlElement

GUIDANCE: Final = FrozenOrderedDict({
    RuleId(FLAKY): Guided(
        note=(
            "make each test pass on its first run: pass in the clock, the seed"
            " and the ordering it depends on, and wait on events, not on time"
        ),
        topic=Topic.TESTS,
    )
})
FLAKY_RUNS: Final = FrozenOrderedSet(("flakyFailure", "flakyError"))
TEST_OUTCOMES: Final = FrozenOrderedDict({
    "failure": "nextest:failure",
    "error": "nextest:error",
    **FrozenOrderedDict((run, "nextest:flaky") for run in FLAKY_RUNS),
})
UNFINISHED: Final = FrozenOrderedSet(("failure", "error", "skipped"))
RETRIES: Final = FrozenOrderedSet((
    "flakyFailure",
    "flakyError",
    "rerunFailure",
    "rerunError",
))
MISSED: Final = "cargo-mutants:missed"
MUTATION_FATES: Final[FrozenOrderedDict[str, Fate]] = FrozenOrderedDict({
    "CaughtMutant": "killed",
    "Timeout": "killed",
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
    matched = FrozenOrderedSet(
        (binary, test)
        for binary, suite in suites.items()
        for test, details in suite.testcases.items()
        if details.status == "matches"
    )
    return matched <= finished and not (matched & retried)


def junit_cases(report: XmlElement) -> FrozenList[tuple[str, XmlElement]]:
    return FrozenList(
        (suite.attribute("name"), case)
        for suite in report.children
        if suite.tag == "testsuite"
        for case in suite.children
        if case.tag == "testcase"
    )


@final
@record
class NextestRun:
    findings: FrozenList[Finding] = field(default_factory=FrozenList)
    flaky: bool = False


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
        rule=ended.rule, message=f"{binary} {case.attribute('name')}: {message}"
    )


def nextest_run(report: XmlElement) -> NextestRun:
    outcomes = FrozenList(
        (binary, case, ended)
        for binary, case in junit_cases(report)
        if (ended := first_outcome(case)) is not None
    )
    return NextestRun(
        findings=FrozenList(
            case_finding(binary, case=case, ended=ended)
            for binary, case, ended in outcomes
        ),
        flaky=any(ended.outcome.tag in FLAKY_RUNS for _, _, ended in outcomes),
    )


def ran_with(case: XmlElement, *, tags: OrderedSet[str]) -> bool:
    return any(child.tag in tags for child in case.children)


def flaky_run(
    report: XmlElement,
    *,
    listings: Mapping[str, Result[NextestList, Malformed]],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    listed = collected(
        Err(listing.error)
        if isinstance(listing, Err)
        else Ok((glob, listing.value))
        for glob, listing in listings.items()
    )
    if isinstance(listed, Err):
        return Err(listed.error)
    cases = junit_cases(report)
    finished = FrozenOrderedSet(
        (binary, case.attribute("name"))
        for binary, case in cases
        if not ran_with(case, tags=UNFINISHED)
    )
    retried = FrozenOrderedSet(
        (binary, case.attribute("name"))
        for binary, case in cases
        if ran_with(case, tags=RETRIES)
    )
    stale = FrozenOrderedSet(
        glob
        for glob, listing in listed.value
        if no_retry_needed(listing, finished=finished, retried=retried)
    )
    issues = stale_exceptions(
        FrozenList(
            entry
            for entry in exceptions.entries
            if entry.rule == FLAKY and str(entry.path) in stale
        )
    )
    return Ok(summarized(FrozenList(map(issue_line, issues))))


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


type Summary = Literal[
    "Success", "Failure", "MissedMutant", "CaughtMutant", "Timeout", "Unviable"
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
    mutants: Result[Sequence[Mutant], Malformed]
    outcomes: Result[MutationReport, Malformed] | None = None
    eligible: Result[Sequence[Mutant], Malformed] | None = None


def mutation_trials(
    discovered: Sequence[Mutant], *, report: MutationReport
) -> FrozenList[tuple[Mutant, str]] | None:
    trials = FrozenList(
        (trial.mutant, trial.summary)
        for trial in report.outcomes
        if trial.mutant is not None
    )
    if (
        sorted((item.file, item.name) for item in discovered)
        != sorted((item.file, item.name) for item, _ in trials)
        or any(trial.summary == "Failure" for trial in report.outcomes)
        or any(
            trial.mutant is None and trial.summary != "Success"
            for trial in report.outcomes
        )
    ):
        return None
    return trials


def mutation_path_matches(path: PurePosixPath, *, glob: Glob) -> bool:
    return (
        glob.matches(path)
        if len(glob.parts) > 1
        else any(glob.matches(PurePosixPath(part)) for part in path.parts)
    )


def mutant_finding(item: Mutant) -> Finding:
    line = item.span.start.line if item.span else None
    return Finding(
        rule=MISSED,
        message=item.name,
        path=PurePosixPath(item.file.as_posix()),
        line=line,
    )


def package_scores(
    trials: Sequence[tuple[Mutant, str]],
) -> FrozenOrderedDict[str, Tally]:
    packages = FrozenOrderedSet(item.package for item, _ in trials)
    return FrozenOrderedDict(
        (
            package,
            tallied(
                FrozenList(
                    fate
                    for item, summary in trials
                    if item.package == package
                    and (fate := MUTATION_FATES.get(summary))
                )
            ),
        )
        for package in packages
    )


def failing_packages(scores: Mapping[str, Tally]) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        package for package, tally in scores.items() if not tally.passes()
    )


def mutation_run(
    ran: MutantsRun, *, exceptions: Exceptions
) -> Result[Outcome, Malformed]:
    if isinstance(ran.mutants, Err):
        return Err(ran.mutants.error)
    discovered = ran.mutants.value
    report = (
        ran.outcomes
        if ran.outcomes is not None
        else Ok(MutationReport(outcomes=FrozenList()))
    )
    if isinstance(report, Err):
        return Err(report.error)
    trials = mutation_trials(discovered, report=report.value)
    if trials is None:
        return Ok(
            summarized(
                FrozenList((
                    "cargo-mutants did not report a complete mutation run; fix: review the tool log",
                ))
            )
        )
    eligible = ran.eligible if ran.eligible is not None else Ok(())
    if isinstance(eligible, Err):
        return Err(eligible.error)
    omitted = FrozenOrderedSet(eligible.value) - FrozenOrderedSet(discovered)
    entries = FrozenList(
        entry for entry in exceptions.entries if entry.rule == MUTATION
    )
    counted = FrozenList(
        (item, summary)
        for item, summary in trials
        if not any(
            mutation_path_matches(item.file, glob=entry.path)
            for entry in entries
        )
    )
    scores = package_scores(counted)
    failing = failing_packages(scores)
    unexcused = failing_packages(package_scores(trials))
    missed = FrozenList(
        item for item, summary in counted if summary == "MissedMutant"
    )
    uncertain = (
        *(item.file for item in omitted),
        *(
            item.file
            for item, summary in trials
            if summary == "MissedMutant" and item.package in unexcused
        ),
    )
    issues = stale_exceptions(
        FrozenList(
            entry
            for entry in entries
            if not any(
                mutation_path_matches(file, glob=entry.path)
                for file in uncertain
            )
        )
    )
    reported = FrozenList(
        mutant_finding(item) for item in missed if item.package in failing
    )
    outcome = summarized(
        FrozenList((
            *(
                f"{found.path}: {found.message}; fix: add a test that catches the mutant, or a `mutation` exception with its reason"
                for found in reported
            ),
            *map(issue_line, issues),
        ))
    )
    return Ok(
        replace(
            outcome,
            lines=FrozenList((
                *(
                    f"{package}: {tally.text()}"
                    for package, tally in scores.items()
                ),
                *(
                    f"{item.file}: {item.name}: missed"
                    for item in missed
                    if item.package not in failing
                ),
                *outcome.lines,
            )),
            findings=FrozenList((*reported, *map(stale_finding, issues))),
        )
    )
