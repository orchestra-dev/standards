from pathlib import PurePosixPath
from typing import Final

import pytest
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import entry, load, ok
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.schema import Wanted, decoded
from checks.rules.repository import run_steps
from checks.rules.repository.run_steps import (
    STEP_FILE,
    Workflow,
    WorkflowJob,
    WorkflowStep,
)
from tests.texts import known, workflows_run

PATH: Final = PurePosixPath(".github/workflows/ci.yml")


def from_yaml(source: str) -> Workflow:
    records = known(FrozenList((Wanted(schema=STEP_FILE, text=source),)))
    return ok(decoded(records, schema=STEP_FILE, source=source))


def findings(path: PurePosixPath, *, file: Workflow) -> FrozenList[str]:
    return FrozenList(run_steps.findings(path, file=file))


def named(line: str, end: str) -> str:
    start, _, _ = line.partition(end)
    return start


def faults(script: str, shell: str | None = None) -> str:
    step = WorkflowStep(run=script, shell=shell)
    found = findings(
        PATH,
        file=Workflow(
            jobs=FrozenOrderedDict.of({
                "build": WorkflowJob(steps=FrozenList((step,)))
            }),
        ),
    )
    assert_lines_name_the_fix(found)
    prefix = f"{PATH}: job `build` step 1 uses "
    assert all(line.startswith(prefix) for line in found)
    return "\n".join(
        named(line.removeprefix(prefix), " [workflows/run]; fix: ")
        for line in found
    )


@pytest.mark.parametrize(
    "script",
    FrozenList((
        "cargo build --release",
        "npm ci --prefix a\nnpm ci --prefix b\n",
        'uv run --project "$ROOT/checks" \\\n  python -I -m checks run "${PART}"\n',
        'echo "$GOBIN" >>"$GITHUB_PATH"',
        "sed 's|$|/bin|; s/a/b/' file",
        "git -c user.name=ci commit -m 'for now; if ever'",
        "pip install -e .",
        "# a comment | with operators\nmake",
        "make \\\n  for",
        "echo '$(date) ${NAME#prefix}'",
        "",
    )),
)
def test_plain_commands_pass(script: str) -> None:
    assert not faults(script)
    assert not faults(script, "bash")


@pytest.mark.parametrize(
    ("script", "named"),
    FrozenList((
        ("go env GOPATH | sed s/a/b/", "`|`"),
        ("make a && make b", "`&&`"),
        ("make a || true", "`||`"),
        ("make a; make b", "`;`"),
        ("serve &", "`&`"),
        ("(cd a && make)", "`(`, `&&`, `)`"),
        ('echo "$(date)"', "a command substitution"),
        ("echo $(date)", "`(`, `)`"),
        ("echo `date`", "a command substitution"),
        ("for part in a b; do\n  make $part\ndone", "`for`, `;`"),
        ("if [ -f a ]; then make; fi", "`if`, `;`"),
        ("while read line", "`while`"),
        ('case "$A" in', "`case`"),
        ("source env", "`source`"),
        ("eval make", "`eval`"),
        ("VALUE=1 make", "a variable assignment"),
        ("export_value=1", "a variable assignment"),
        ('echo "${NAME#prefix}"', "a `${…}` expansion with an operator"),
        ("make < input", "`<`"),
        ("cat <<EOF", "`<<`"),
        ("make 2>&1", "`>&`"),
        ("echo ${{ inputs.name }}", "a `${{ }}` expression"),
        ("python -c 'print(1)'", "inline `python -c` code"),
        ("uv run python3.15 -I -c 'print(1)'", "inline `python3.15 -c` code"),
        ("/usr/bin/node -e 1", "inline `node -e` code"),
        ("bash -c make", "inline `bash -c` code"),
        ("node -e 1 -p 2", "inline `node -e` code"),
        ("pyth\\\non -c 1", "inline `python -c` code"),
        ("echo 'unclosed", "an unclosed quote"),
    )),
)
def test_shell_logic_and_inline_code_fail(script: str, named: str) -> None:
    assert faults(script) == named


def test_a_fault_is_named_once_a_step() -> None:
    assert faults("a | b\nc | d\n") == "`|`"


@pytest.mark.parametrize(
    "shell",
    FrozenList(("python", "pwsh", "sh", "bash -e {0}")),
)
def test_a_step_runs_under_bash_alone(shell: str) -> None:
    assert faults("make", shell) == f"`shell: {shell}`"


def test_every_place_a_shell_is_set_is_checked() -> None:
    file = from_yaml("""\
defaults:
  run:
    shell: python
jobs:
  build:
    defaults:
      run:
        shell: python
    steps:
      - uses: action
runs:
  using: composite
  steps:
    - run: a | b
      shell: bash
""")
    assert FrozenList(
        named(line, " [")
        for line in findings(PurePosixPath("action.yml"), file=file)
    ) == (
        "action.yml: the defaults uses `shell: python`",
        "action.yml: step 1 uses `|`",
        "action.yml: the defaults of job `build` uses `shell: python`",
    )


def test_a_job_or_action_without_steps_checks_only_its_defaults() -> None:
    file = from_yaml(
        "jobs:\n  build:\n    defaults:\n      run:\n        shell: python\n"
    )
    assert FrozenList(
        named(line, " [")
        for line in findings(PurePosixPath("a.yml"), file=file)
    ) == ("a.yml: the defaults of job `build` uses `shell: python`",)
    action = FrozenOrderedDict.of({"action.yml": "runs:\n  using: composite\n"})
    assert workflows_run("", load(None), action).lines == ("All checks passed",)


def test_a_composite_action_without_steps_keeps_its_runner() -> None:
    action = from_yaml("runs:\n  using: composite\n")
    assert action == Workflow(using="composite")
    assert not findings(PurePosixPath("action.yml"), file=action)


def test_only_a_composite_action_runs_its_steps() -> None:
    steps = FrozenList((WorkflowStep(run="a | b"),))
    path = PurePosixPath("action.yml")
    assert not findings(path, file=Workflow(steps=steps))
    assert not findings(path, file=Workflow(using="node24", steps=steps))


def test_a_file_that_is_no_workflow_has_no_steps() -> None:
    assert not findings(PATH, file=Workflow())


WORKFLOW: Final = """\
on: push
jobs:
  build:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
      - run: make a && make b
"""


def test_the_workflows_check_reports_and_excepts_a_run_step() -> None:
    files = FrozenOrderedDict.of({PATH.as_posix(): WORKFLOW})
    found = workflows_run("", load(None), files)
    assert found.status == 1
    first, summary = found.lines
    assert first.startswith(f"{PATH}: job `build` step 2 uses `&&`")
    assert summary == "Found 1 issues"
    excepted = entry(PATH.as_posix(), rule="workflows/run")
    excepting = load(excepted)
    assert workflows_run("", excepting, files).status == 0
    stale = workflows_run(
        "",
        excepting,
        FrozenOrderedDict.of({PATH.as_posix(): "on: push\n"}),
    )
    assert "matches no finding" in next(iter(stale.lines))
