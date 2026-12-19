import os
from typing import Final
lazy from pathlib import Path

from standards_testkit.end_to_end import run_part
from standards_testkit.helpers import entry, git_environment
from standards_testkit.worktrees import write
from std.collections import FrozenOrderedDict

from checks.runtime.git import git

WORKFLOW: Final = ".github/workflows/ci.yml"
RUNNER_IN_JOB_ENV: Final = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    env:
      SCRATCH: ${{ runner.temp }}/scratch
    steps:
      - run: echo "$SCRATCH"
      - run: import os
        shell: python
"""
IGNORING_EVERY_ERROR: Final = """\
paths:
  .github/workflows/**/*.yml:
    ignore:
      - .+
"""
UVX_ON_THE_MACHINE: Final = (
    '#!/bin/sh\nexec "$(PATH=${PATH#*:} command -v uvx)" "$@"\n'
)
MACHINE_TOOL: Final = (
    "#!/bin/sh\necho '<stdin>:1:1: from the machine'\nexit 1\n"
)
MACHINE_TOOLS: Final = ("uvx", "shellcheck", "pyflakes")


def test_the_pinned_tools_check_workflows_whatever_the_machine_has(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "bin/uvx": UVX_ON_THE_MACHINE,
            "bin/shellcheck": MACHINE_TOOL,
            "bin/pyflakes": MACHINE_TOOL,
        }),
    )
    for tool in MACHINE_TOOLS:
        (tmp_path / "bin" / tool).chmod(0o755)
    inherited = FrozenOrderedDict.of(os.environ).get("PATH", "")
    environment = git_environment(f"{tmp_path / 'bin'}:{inherited}")
    project = tmp_path / "project"
    write(
        project,
        files=FrozenOrderedDict.of({
            WORKFLOW: RUNNER_IN_JOB_ENV,
            "exceptions.toml": entry(WORKFLOW, rule="workflows/run"),
            ".github/actionlint.yaml": IGNORING_EVERY_ERROR,
        }),
    )
    _ = git(environment, "init", "-q", directory=str(project))
    _ = git(environment, "add", "-A", directory=str(project))
    run = run_part(
        "python",
        "workflows",
        project=project,
        environment=environment,
    )
    assert len(run.checks) == 1, run.output
    (result,) = run.checks
    log = run.log("workflows")
    (issue,) = (
        line for line in log.splitlines() if line.startswith(".github/")
    )
    assert result.status == "failed"
    assert issue.startswith(f"{WORKFLOW}:6:")
    assert "[workflows/expression]" in issue
    assert "from the machine" not in log
