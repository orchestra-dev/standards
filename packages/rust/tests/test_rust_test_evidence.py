from enum import Enum
from json import dumps
from typing import Final

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Finding, Outcome
from standards_testkit.helpers import entry, excepted, ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from standards_rust.rules.evidence import (
    NextestRun,
    NextestStability,
    mutation_run,
)
from tests.texts import flaky_run, mutants_run, nextest_run


def flaky(texts: OrderedMapping[str, str], *listed: tuple[str, str]) -> Outcome:
    listings = FrozenOrderedDict.of({
        glob: texts.get(path, "") for glob, path in listed
    })
    return flaky_run(texts.get("junit.xml", ""), listings, excepted(texts))


def junit(*cases: str) -> str:
    return (
        '<testsuites name="nextest-run"><testsuite name="app">'
        f"{''.join(cases)}</testsuite></testsuites>"
    )


def case(name: str, *outcomes: str) -> str:
    inner = "".join(f"<{outcome}/>" for outcome in outcomes)
    return f'<testcase name="{name}">{inner}</testcase>'


def test_nextest_reports_the_first_outcome_of_each_case() -> None:
    report = junit(
        case("passes", "system-out"),
        case(
            "fails",
            "system-out",
            'failure message="boom" type="panic"',
            "flakyFailure",
        ),
        case("errs", 'error type="abort"'),
        case("bare", "failure"),
    ).replace(
        "</testsuites>",
        f'<other name="x">{case("no", "failure")}</other></testsuites>',
    )
    assert nextest_run(report) == NextestRun(
        findings=FrozenList((
            Finding(rule="nextest:failure", message="app fails: boom"),
            Finding(rule="nextest:error", message="app errs: abort"),
            Finding(rule="nextest:failure", message="app bare: "),
        )),
    )


@pytest.mark.parametrize("retried", FrozenList(("flakyFailure", "flakyError")))
def test_a_flaky_first_outcome_marks_the_run_flaky(retried: str) -> None:
    report = junit(case("retried", retried))
    assert nextest_run(report) == NextestRun(
        findings=FrozenList((
            Finding(rule="nextest:flaky", message="app retried: "),
        )),
        stability=NextestStability.FLAKY,
    )


def test_a_run_without_a_report_found_nothing() -> None:
    assert NextestRun() == NextestRun(
        findings=FrozenList(), stability=NextestStability.STABLE
    )
    report = junit(case("passes"))
    assert nextest_run(report) == NextestRun()


def mutated(texts: OrderedMapping[str, str]) -> Outcome:
    ran = mutants_run(texts.get("mutants.json", ""), texts.get("outcomes.json"))
    return ok(mutation_run(ran))


def test_nextest_checks_exceptions_against_the_tool_filter() -> None:
    entries = entry("cases::{first,second}", rule="flaky") + entry(
        "old_*",
        rule="flaky",
    )
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entries,
        "junit.xml": junit(case("cases::first", "flakyFailure")),
        "matches.json": dumps(
            FrozenOrderedDict.of({
                "rust-suites": FrozenOrderedDict.of({
                    "app": FrozenOrderedDict.of({
                        "status": "listed",
                        "testcases": FrozenOrderedDict.of({
                            "cases::first": FrozenOrderedDict.of({
                                "filter-match": FrozenOrderedDict.of({
                                    "status": "matches",
                                }),
                            }),
                        }),
                    }),
                }),
            }),
            default=dict,
        ),
        "empty.json": dumps(
            FrozenOrderedDict.of({"rust-suites": EMPTY_MAPPING}),
            default=dict,
        ),
    })
    outcome = flaky(
        texts,
        ("cases::{first,second}", "matches.json"),
        ("old_*", "empty.json"),
    )
    assert outcome.status == 1
    first, summary = outcome.lines
    assert "exceptions.toml (old_*, flaky)" in first
    assert summary == "Found 1 issues"
    passed = texts | FrozenOrderedDict.of({
        "junit.xml": junit(case("cases::first")),
    })
    assert flaky(passed, ("cases::{first,second}", "matches.json")).status == 1
    failed = texts | FrozenOrderedDict.of({
        "junit.xml": junit(case("cases::first", "failure")),
    })
    assert flaky(failed, ("cases::{first,second}", "matches.json")).status == 0


def test_nextest_does_not_use_a_skipped_suite_as_evidence() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("old_*", rule="flaky"),
        "junit.xml": junit(),
        "report.json": dumps(
            FrozenOrderedDict.of({
                "rust-suites": FrozenOrderedDict.of({
                    "app": FrozenOrderedDict.of({
                        "status": "skipped",
                        "testcases": EMPTY_MAPPING,
                    }),
                }),
            }),
            default=dict,
        ),
    })
    assert flaky(texts, ("old_*", "report.json")).status == 0


def mutation_report(
    file: str,
    name: str,
    summary: str,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "scenario": FrozenOrderedDict.of({
            "Mutant": FrozenOrderedDict.of({
                "file": file,
                "name": name,
                "package": "app",
            }),
        }),
        "summary": summary,
    })


def test_a_missed_mutant_is_listed_and_a_timed_out_mutant_is_untested() -> None:
    texts = FrozenOrderedDict.of({
        "mutants.json": dumps(
            FrozenList((
                FrozenOrderedDict.of({
                    "file": "src/core.rs",
                    "name": "missed",
                    "package": "app",
                }),
                FrozenOrderedDict.of({
                    "file": "src/core.rs",
                    "package": "app",
                    "name": "slow",
                    "span": FrozenOrderedDict.of({
                        "start": FrozenOrderedDict.of({"line": 7, "column": 5}),
                    }),
                }),
                FrozenOrderedDict.of({
                    "file": "src/core.rs",
                    "name": "caught",
                    "package": "app",
                }),
            )),
            default=dict,
        ),
        "outcomes.json": dumps(
            FrozenOrderedDict.of({
                "outcomes": FrozenList((
                    mutation_report("src/core.rs", "missed", "MissedMutant"),
                    FrozenOrderedDict.of({
                        "scenario": FrozenOrderedDict.of({
                            "Mutant": FrozenOrderedDict.of({
                                "file": "src/core.rs",
                                "package": "app",
                                "name": "slow",
                                "span": FrozenOrderedDict.of({
                                    "start": FrozenOrderedDict.of({
                                        "line": 7,
                                        "column": 5,
                                    }),
                                }),
                            }),
                        }),
                        "summary": "Timeout",
                    }),
                    mutation_report("src/core.rs", "caught", "CaughtMutant"),
                )),
            }),
            default=dict,
        ),
    })
    outcome = mutated(texts)
    assert outcome.findings == ()
    assert outcome.status == 1
    assert outcome.lines == (
        "app: 1 killed, 1 survived, 1 untested",
        "src/core.rs: missed: missed",
    )


class TrialReports(Enum):
    UNIQUE = "unique"
    DUPLICATE = "duplicate"


@pytest.mark.parametrize(
    "reports", FrozenList((TrialReports.UNIQUE, TrialReports.DUPLICATE))
)
def test_mutation_reports_only_functions_with_completed_trials(
    *,
    reports: TrialReports,
) -> None:
    cases = FrozenList((
        ("first", "try_1", "MissedMutant"),
        ("first", "try_2", "MissedMutant"),
        ("second", "try_3", "CaughtMutant"),
        ("third", "try_4", "MissedMutant"),
        ("third", "try_5", "Timeout"),
        ("fourth", "try_6", "Unviable"),
    ))
    prepared = FrozenList(
        (
            FrozenOrderedDict.of({
                "file": "src/core.rs",
                "name": name,
                "package": "app",
                "function": FrozenOrderedDict.of({"function_name": function}),
            }),
            summary,
        )
        for function, name, summary in cases
    )
    mutants = FrozenList(mutant for mutant, _ in prepared)
    trials = FrozenList(
        FrozenOrderedDict.of({
            "scenario": FrozenOrderedDict.of({"Mutant": mutant}),
            "summary": summary,
        })
        for mutant, summary in prepared
    )
    reported = (
        FrozenList((*trials, next(iter(trials))))
        if reports is TrialReports.DUPLICATE
        else trials
    )
    outcome = mutated(
        FrozenOrderedDict.of({
            "mutants.json": dumps(mutants, default=dict),
            "outcomes.json": dumps(
                FrozenOrderedDict.of({"outcomes": reported}), default=dict
            ),
        })
    )
    expected = FrozenOrderedDict.of({
        "src/core.rs::first": 2,
        "src/core.rs::second": 0,
    })
    assert outcome.survivors == (
        FrozenOrderedDict() if reports is TrialReports.DUPLICATE else expected
    )


def test_mutation_distinguishes_no_mutants_from_an_incomplete_report() -> None:
    texts = FrozenOrderedDict.of({"mutants.json": "[]"})
    assert mutated(texts).status == 0
    listed = texts | FrozenOrderedDict.of({
        "mutants.json": dumps(
            FrozenList((
                FrozenOrderedDict.of({
                    "file": "src/lib.rs",
                    "name": "mutant",
                    "package": "app",
                }),
            )),
            default=dict,
        ),
    })
    assert mutated(listed).status == 1


def test_nextest_does_not_use_unrun_matching_tests_as_evidence() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("cases::*", rule="flaky"),
        "junit.xml": junit(case("cases::first")),
        "report.json": dumps(
            FrozenOrderedDict.of({
                "rust-suites": FrozenOrderedDict.of({
                    "app": FrozenOrderedDict.of({
                        "status": "listed",
                        "testcases": FrozenOrderedDict.of({
                            "cases::first": FrozenOrderedDict.of({
                                "filter-match": FrozenOrderedDict.of({
                                    "status": "matches",
                                }),
                            }),
                            "cases::other": FrozenOrderedDict.of({
                                "filter-match": FrozenOrderedDict.of({
                                    "status": "matches",
                                }),
                            }),
                        }),
                    }),
                }),
            }),
            default=dict,
        ),
    })
    assert flaky(texts, ("cases::*", "report.json")).status == 0


CAUGHT: Final = mutation_report("src/lib.rs", "mutant", "CaughtMutant")


@pytest.mark.parametrize(
    "outcomes",
    FrozenList((
        FrozenList((
            FrozenOrderedDict.of({
                "scenario": "Baseline",
                "summary": "Timeout",
            }),
            CAUGHT,
        )),
        FrozenList((
            FrozenOrderedDict.of({
                "scenario": "Baseline",
                "summary": "Success",
            }),
            mutation_report("src/lib.rs", "mutant", "Failure"),
        )),
    )),
)
def test_a_failed_trial_or_baseline_makes_the_run_incomplete(
    outcomes: OrderedSequence[OrderedMapping[str, object]],
) -> None:
    texts = FrozenOrderedDict.of({
        "mutants.json": dumps(
            FrozenList((
                FrozenOrderedDict.of({
                    "file": "src/lib.rs",
                    "name": "mutant",
                    "package": "app",
                }),
            )),
            default=dict,
        ),
        "outcomes.json": dumps(
            FrozenOrderedDict.of({"outcomes": outcomes}),
            default=dict,
        ),
    })
    assert mutated(texts).lines == (
        "cargo-mutants did not report a complete mutation run; fix: review the tool log",
        "Found 1 issues",
    )
    complete = FrozenList((
        FrozenOrderedDict.of({"scenario": "Baseline", "summary": "Success"}),
        CAUGHT,
    ))
    finished = texts | FrozenOrderedDict.of({
        "outcomes.json": dumps(
            FrozenOrderedDict.of({"outcomes": complete}),
            default=dict,
        ),
    })
    assert mutated(finished).lines == ("app: 1 killed, 0 survived, 0 untested",)


def test_a_passed_test_with_output_is_evidence() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("cases::first", rule="flaky"),
        "junit.xml": junit(case("cases::first", "system-out")),
        "report.json": dumps(
            FrozenOrderedDict.of({
                "rust-suites": FrozenOrderedDict.of({
                    "app": FrozenOrderedDict.of({
                        "status": "listed",
                        "testcases": FrozenOrderedDict.of({
                            "cases::first": FrozenOrderedDict.of({
                                "filter-match": FrozenOrderedDict.of({
                                    "status": "matches",
                                }),
                            }),
                        }),
                    }),
                }),
            }),
            default=dict,
        ),
    })
    assert flaky(texts, ("cases::first", "report.json")).status == 1
