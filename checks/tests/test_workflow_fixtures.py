import os
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from standards_testkit.end_to_end import run_part
from standards_testkit.helpers import entry, git_environment
from standards_testkit.worktrees import write
from std.collections import FrozenOrderedDict

from checks.runtime.git import git

RUNNER_IN_JOB_ENV: Final = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    env:
      SCRATCH: ${{ runner.temp }}/scratch
    steps:
      - run: echo "$SCRATCH"
"""
RUNNER_IN_STEP_ENV: Final = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo "$SCRATCH"
        env:
          SCRATCH: ${{ runner.temp }}/scratch
      - run: import os
        shell: python
"""
UNQUOTED: Final = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo $HOME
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


def verdict(
    project: Path,
    *,
    files: Mapping[str, str],
    path: str,
) -> tuple[str, int]:
    write(project, files=files)
    environment = git_environment(path)
    _ = git(environment, "init", "-q", directory=str(project))
    _ = git(environment, "add", "-A", directory=str(project))
    run = run_part(
        "python",
        "workflows",
        project=project,
        environment=environment,
    )
    (result,) = run.checks
    issues = f"\n{run.log('workflows')}".count("\n.github/workflows/")
    return result.status, issues


def verdicts(
    tmp_path: Path,
    projects: Mapping[str, Mapping[str, str]],
) -> FrozenOrderedDict[str, tuple[str, int]]:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "bin/uvx": UVX_ON_THE_MACHINE,
            "bin/shellcheck": MACHINE_TOOL,
            "bin/pyflakes": MACHINE_TOOL,
        }),
    )
    for tool in ("uvx", "shellcheck", "pyflakes"):
        (tmp_path / "bin" / tool).chmod(0o755)
    path = (
        f"{tmp_path / 'bin'}:{FrozenOrderedDict.of(os.environ).get('PATH', '')}"
    )
    return FrozenOrderedDict(
        (checkout, verdict(tmp_path / checkout, files=files, path=path))
        for checkout, files in projects.items()
    )


def test_the_pinned_tools_check_workflows_whatever_the_machine_has(
    tmp_path: Path,
) -> None:
    workflow = ".github/workflows/ci.yml"
    assert verdicts(
        tmp_path,
        FrozenOrderedDict.of({
            "job": FrozenOrderedDict.of({workflow: RUNNER_IN_JOB_ENV}),
            "step": FrozenOrderedDict.of({
                workflow: RUNNER_IN_STEP_ENV,
                "exceptions.toml": entry(workflow, rule="workflows/run"),
            }),
            "inline": FrozenOrderedDict.of({workflow: RUNNER_IN_STEP_ENV}),
            "relaxed": FrozenOrderedDict.of({
                workflow: RUNNER_IN_JOB_ENV,
                ".github/actionlint.yaml": IGNORING_EVERY_ERROR,
            }),
            "unquoted": FrozenOrderedDict.of({workflow: UNQUOTED}),
            "excepted": FrozenOrderedDict.of({
                workflow: UNQUOTED,
                "exceptions.toml": entry(
                    workflow,
                    rule="workflows/shellcheck/SC2086",
                ),
            }),
        }),
    ) == FrozenOrderedDict.of({
        "job": ("failed", 1),
        "step": ("passed", 0),
        "inline": ("failed", 1),
        "relaxed": ("failed", 1),
        "unquoted": ("failed", 1),
        "excepted": ("passed", 0),
    })
