from json import dumps
from pathlib import PurePosixPath
from typing import Final, Literal

import pytest
from standards_testkit.fixes import assert_findings_name_the_fix
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from checks.base.values import Finding, Outcome
from checks.rules.repository.workflows import actionlint_failed
from tests.texts import workflows_result, workflows_run

FINDING: Final = dumps(
    FrozenOrderedDict.of({
        "message": 'context "runner" is not allowed here',
        "filepath": ".github/workflows/ci.yml",
        "line": 7,
        "column": 14,
        "kind": "expression",
    }),
    default=dict,
)


def test_a_finding_fails_with_its_rule_and_fix() -> None:
    outcome = workflows_run(f"{FINDING}\n", load(None))
    assert outcome.status == 1
    assert outcome.lines == (
        (
            '.github/workflows/ci.yml:7:14: context "runner" is not allowed here'
            " [workflows/expression]; fix: correct the workflow as actionlint"
            " says, or, if it can't apply, a `workflows/expression` exception"
            " with its reason"
        ),
        "Found 1 issues",
    )
    assert outcome.findings == (
        Finding(
            rule="workflows/expression",
            message='context "runner" is not allowed here',
            path=PurePosixPath(".github/workflows/ci.yml"),
            line=7,
        ),
    )
    assert_findings_name_the_fix(outcome)


def test_an_excepted_finding_is_not_reported() -> None:
    excepting = entry(".github/workflows/ci.yml", rule="workflows/expression")
    outcome = workflows_run(f"{FINDING}\n", load(excepting))
    assert outcome == Outcome(lines=FrozenList(("All checks passed",)))


ACTION: Final = "action.yml"
SCRIPTED: Final = """\
runs:
  using: composite
  steps:
    - shell: python
      run: print(1)
"""


def test_a_run_step_finding_is_reported_at_its_file_without_the_path() -> None:
    outcome = workflows_run(
        "",
        load(None),
        FrozenOrderedDict.of({ACTION: SCRIPTED}),
    )
    (line, _) = outcome.lines
    assert line.startswith(f"{ACTION}: ")
    assert outcome.findings == (
        Finding(
            rule="workflows/run",
            message=line.removeprefix(f"{ACTION}: "),
            path=PurePosixPath(ACTION),
        ),
    )
    exceptions = load(entry(ACTION, rule="workflows/run"))
    excepted = workflows_run(
        "",
        exceptions,
        FrozenOrderedDict.of({ACTION: SCRIPTED}),
    )
    assert excepted == Outcome(lines=FrozenList(("All checks passed",)))


SHELLCHECK: Final = dumps(
    FrozenOrderedDict.of({
        "message": (
            "shellcheck reported issue in this script: SC2086:info:1:6: Double"
            " quote to prevent globbing and word splitting"
        ),
        "filepath": ".github/workflows/ci.yml",
        "line": 6,
        "column": 9,
        "kind": "shellcheck",
    }),
    default=dict,
)


def test_a_shellcheck_exception_covers_only_its_code() -> None:
    for code, status in (("SC2086", 0), ("SC2046", 1)):
        rule = f"workflows/shellcheck/{code}"
        excepting = entry(".github/workflows/ci.yml", rule=rule)
        found = workflows_run(SHELLCHECK, load(excepting))
        assert found.status == status, code


def test_a_shellcheck_code_outside_a_shellcheck_finding_keeps_its_kind() -> (
    None
):
    finding = FINDING.replace("is not allowed here", "names SC2086")
    found = workflows_run(f"{finding}\n", load(None))
    assert "[workflows/expression]" in next(iter(found.lines))


def test_extra_actionlint_details_do_not_change_the_finding() -> None:
    extra = FINDING.replace('"line": 7', '"line": 7, "endColumn": 19')
    assert workflows_run(extra, load(None)) == workflows_run(
        FINDING, load(None)
    )


def test_actionlint_fields_are_validated_before_reporting() -> None:
    malformed = FINDING.replace('"line": 7', '"line": "7"')
    found = workflows_result(malformed, load(None))
    assert isinstance(found, Err)
    assert "ActionlintError: line:" in found.error.message


def test_clean_actionlint_output_reports_the_stale_workflow_exception() -> None:
    excepting = entry(".github/workflows/ci.yml", rule="workflows/expression")
    found = workflows_run("", load(excepting))
    assert found.status == 1
    assert "matches no finding" in next(iter(found.lines))


@pytest.mark.parametrize(
    ("status", "errors", "outcome"),
    FrozenList((
        (0, "", "reported"),
        (0, "{}", "reported"),
        (1, "{}", "reported"),
        (1, "", "crashed"),
        (2, "{}", "crashed"),
        (127, "", "crashed"),
    )),
)
def test_actionlint_fails_on_a_crash_or_an_error_status_without_errors(
    status: int,
    errors: str,
    *,
    outcome: Literal["crashed", "reported"],
) -> None:
    assert actionlint_failed(status, errors=errors) is (outcome == "crashed")
