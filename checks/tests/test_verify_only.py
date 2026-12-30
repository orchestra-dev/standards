from pathlib import PurePosixPath
from typing import Final

import pytest
from standards_testkit.fixes import assert_findings_name_the_fix
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from checks.base.values import Finding
from checks.rules.repository.run_steps import WorkflowJob
from checks.rules.repository.verify_only import is_placeholder
from tests.texts import workflows_run

STANDARDS: Final = ".github/workflows/standards.yml"
PULL_REQUEST: Final = ".github/workflows/pull-request.yml"
VERIFIED: Final = """\
name: Standards
on:
  merge_group:
  push:
    branches: [main]
jobs:
  verify:
    name: checks
    runs-on: ubuntu-24.04
    steps:
      - run: uv run python -I -m checks verify
"""
QUEUE: Final = (
    VERIFIED
    + """\
        if: github.event_name == 'push'
      - run: uv run python -I -m checks verify --reuse-proof
        if: github.event_name == 'merge_group'
"""
)
RAN: Final = """\
on: [pull_request, merge_group]
jobs:
  checks:
    runs-on: ubuntu-24.04
    steps:
      - run: uv run python -I -m checks run
"""
VERDICT: Final = """\
  verdict:
    name: checks / verdict
    runs-on: ubuntu-24.04
    steps:
      - run: echo "The merge queue verifies this pull request."
"""
PULL_REQUEST_VERDICT: Final = f"""\
on: pull_request
jobs:
{VERDICT}"""
SKIPPED_VERDICT: Final = f"""\
{VERIFIED}{VERDICT}    if: github.event_name == 'pull_request'
"""


@pytest.mark.parametrize(
    "files",
    FrozenList((
        FrozenOrderedDict.of({STANDARDS: VERIFIED}),
        FrozenOrderedDict.of({STANDARDS: QUEUE}),
        FrozenOrderedDict.of({
            STANDARDS: VERIFIED,
            PULL_REQUEST: PULL_REQUEST_VERDICT,
        }),
        FrozenOrderedDict.of({STANDARDS: VERIFIED + VERDICT}),
    )),
)
def test_ci_that_only_verifies_passes(files: OrderedMapping[str, str]) -> None:
    assert workflows_run("", load(None), files).lines == ("All checks passed",)


def test_ci_that_runs_the_checks_fails() -> None:
    outcome = workflows_run(
        "", load(None), FrozenOrderedDict.of({STANDARDS: RAN})
    )
    assert outcome.findings == (
        Finding(
            rule="workflows/verify-only",
            message=(
                "job `checks` runs `checks run`, so CI runs the checks"
                " [workflows/verify-only]; fix: use `checks verify --reuse-proof`"
                " in the merge group and `checks verify` for published or"
                " imported evidence, or,"
                " if it can't apply, a `workflows/verify-only` exception with"
                " its reason"
            ),
            path=PurePosixPath(STANDARDS),
        ),
    )
    assert_findings_name_the_fix(outcome)


def test_a_verdict_that_skips_the_merge_queue_fails() -> None:
    outcome = workflows_run(
        "",
        load(None),
        FrozenOrderedDict.of({STANDARDS: SKIPPED_VERDICT}),
    )
    (finding,) = outcome.findings
    assert finding.rule == "workflows/skipped-check"
    assert finding.message == (
        "job `verdict` reports `checks / verdict` but skips `merge_group`, so"
        " the merge queue counts the skipped check as passed"
        " [workflows/skipped-check]; fix: put the pull request's placeholder"
        " in a workflow that triggers only on `pull_request`, or, if it can't"
        " apply, a `workflows/skipped-check` exception with its reason"
    )
    assert_findings_name_the_fix(outcome)


def test_an_eligible_merge_queue_job_accepts_a_one_pass_event_input() -> None:
    events = iter(("pull_request", "merge_group"))
    assert not is_placeholder(WorkflowJob(), every=events)
