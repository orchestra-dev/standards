from functools import partial
from pathlib import Path
from typing import Final

import pytest
from standards_testkit.helpers import PINS, entry
from standards_testkit.shells import context, faked, log
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import repository, tracked, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
)

from checks.base.values import Failed, Passed, Reason, Skipped, Verdict
from checks.languages.automation import workflow
from checks.plan.declaration import (
    Context,
    Finished,
    Invocation,
)
from checks.plan.verdicts import NOT_STARTED

WORKFLOW: Final = ".github/workflows/ci.yml"


UNQUOTED: Final = (
    '{"message":"shellcheck reported issue in this script: SC2086:info:1:6:'
    ' Double quote to prevent globbing","filepath":".github/workflows/ci.yml",'
    '"line":6,"column":9,"kind":"shellcheck"}\n'
)


def test_a_project_without_workflows_skips_the_workflows_check(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(root, files=FrozenOrderedDict.of({".github/dependabot.yml": ""}))
    check = workflow(context(root))
    assert check.run == Verdict(
        status=Skipped(reason=Reason(text="no workflows in .github/workflows")),
    )
    assert (check.name, check.tools) == (
        "workflows",
        ("ACTIONLINT", "SHELLCHECK"),
    )


@pytest.fixture
def uvx(tmp_path: Path) -> Path:
    root = repository(tmp_path)
    write(root, files=FrozenOrderedDict.of({WORKFLOW: "on: push\n"}))
    return root


def uvx_run(
    errors: str,
    lint: int,
    fetch: int,
    invocation: Invocation,
) -> Finished:
    _, *arguments, last = invocation.argv
    told = f"{' '.join((*arguments, last))}\n".encode()
    if last == "--version":
        return Finished(status=fetch, stderr=told)
    return Finished(status=lint, stdout=errors.encode(), stderr=told)


def linting(
    root: Path,
    errors: str = "",
    lint: int = 0,
    fetch: int = 0,
) -> Context:
    actionlint = partial(uvx_run, errors, lint, fetch)
    return context(root, tools=faked(actionlint))


def test_workflows_runs_the_pinned_actionlint_over_the_workflows(
    uvx: Path,
) -> None:
    given = linting(uvx)
    assert ran(workflow(given), given=given) == Verdict(status=Passed())
    actionlint = PINS.ACTIONLINT
    shellcheck = PINS.SHELLCHECK
    config = given.logs / "actionlint.yaml"
    assert not config.read_bytes()
    linted = (
        f"-q --from actionlint-py=={actionlint} --with"
        f" shellcheck-py=={shellcheck} actionlint -config-file"
        f" {config.as_posix()} -shellcheck=shellcheck -pyflakes= -format"
        " {{range $err := .}}{{json $err}}\\n{{end}}"
        f" {WORKFLOW}"
    )
    assert log(given, check="workflows").splitlines() == [
        f"-q --from actionlint-py=={actionlint} actionlint --version",
        f"-q --from shellcheck-py=={shellcheck} shellcheck --version",
        linted,
        "All checks passed",
    ]


def test_workflows_reports_what_actionlint_found(uvx: Path) -> None:
    given = linting(uvx, UNQUOTED, 1)
    verdict = ran(workflow(given), given=given)
    assert isinstance(verdict.status, Failed)
    *_, finding, summary = log(given, check="workflows").splitlines()
    assert finding.startswith(f"{WORKFLOW}:6:9: ")
    assert "[workflows/shellcheck/SC2086]" in finding
    assert summary == "Found 1 issues"


def test_workflows_passes_a_finding_the_project_excepts(uvx: Path) -> None:
    write(
        uvx,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry(
                WORKFLOW,
                rule="workflows/shellcheck/SC2086",
            ),
        }),
    )
    tracked(uvx)
    given = linting(uvx, UNQUOTED, 1)
    assert ran(workflow(given), given=given) == Verdict(status=Passed())


@pytest.mark.parametrize(
    ("status", "errors"),
    FrozenList(((1, ""), (2, ""), (2, UNQUOTED))),
)
def test_workflows_fails_when_actionlint_fails_without_findings(
    uvx: Path,
    status: int,
    errors: str,
) -> None:
    given = linting(uvx, errors, status)
    assert ran(workflow(given), given=given) == Verdict(status=Failed())
    assert "All checks passed" not in log(given, check="workflows")
    assert "Found" not in log(given, check="workflows")


def test_workflows_reports_invalid_actionlint_output(uvx: Path) -> None:
    given = linting(uvx, "not json\n")
    result = ran(workflow(given), given=given)
    assert isinstance(result.status, Failed)
    assert result.status.reason is not None
    assert "Invalid JSON" in result.status.reason.text
    *_, last = log(given, check="workflows").splitlines()
    assert last == f"workflows: {result.status.reason.text}"


def test_workflows_fails_naming_the_tool_it_could_not_fetch(uvx: Path) -> None:
    given = linting(uvx, fetch=1)
    pin = PINS.ACTIONLINT
    source = f"https://pypi.org/project/actionlint-py/{pin}/"
    assert ran(workflow(given), given=given) == Verdict(
        status=Failed(
            reason=Reason(text=f"actionlint {pin} not fetched from {source}"),
        ),
    )
    assert len(log(given, check="workflows").splitlines()) == 1


def test_workflows_is_skipped_on_a_machine_without_uvx(uvx: Path) -> None:
    given = linting(uvx, fetch=NOT_STARTED)
    assert ran(workflow(given), given=given) == Verdict(
        status=Skipped(
            reason=Reason(text="uvx not installed", fix="install uvx"),
        ),
    )


ACTION: Final = ".github/actions/build/action.yml"


SCRIPTED: Final = """\
runs:
  using: composite
  steps:
    - shell: bash
      run: |
        for part in a b; do
          make "$part"
        done
    - shell: python
      run: print(1)
"""


def test_workflows_checks_the_steps_of_an_action_without_actionlint(
    uvx: Path,
) -> None:
    (uvx / WORKFLOW).unlink()
    write(uvx, files=FrozenOrderedDict.of({ACTION: SCRIPTED}))
    given = linting(uvx)
    verdict = ran(workflow(given), given=given)
    assert isinstance(verdict.status, Failed)
    first, second, summary = log(given, check="workflows").splitlines()
    assert first.startswith(f"{ACTION}: step 1 uses `for`, `;` [workflows/run]")
    assert second.startswith(f"{ACTION}: step 2 uses `shell: python`")
    assert summary == "Found 2 issues"
    write(
        uvx,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry(ACTION, rule="workflows/run"),
        }),
    )
    tracked(uvx)
    excepted = linting(uvx)
    assert ran(workflow(excepted), given=excepted) == Verdict(status=Passed())
