from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.values import Failed, Passed
from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Verdict
lazy from std.collections import ReadableMapping

WRAPPER: Final = """\
from tally.shell.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
"""
PROGRAM: Final = """\
[project]
name = "tally"

[project.scripts]
tally = "tally.__main__:main"
"""
SOURCES: Final = FrozenOrderedDict.of({
    "pyproject.toml": PROGRAM,
    "src/tally/__main__.py": WRAPPER,
    "src/tally/shell/cli.py": "def main() -> int:\n    return 0\n",
})


def judged(root: Path, *, files: ReadableMapping[str, str]) -> Verdict:
    project = tracked_project(root, files=files)
    return checked(
        "python", check="cli-main", given=real(project, tools=SUBPROCESSES)
    )


def test_the_cli_check_accepts_each_package_wrapper(tmp_path: Path) -> None:
    files = FrozenOrderedDict.of({
        **SOURCES,
        "pyproject.toml": PROGRAM + 'count = "tally.count.__main__:main"\n',
        "src/tally/count/__main__.py": WRAPPER,
    })
    assert isinstance(judged(tmp_path / "project", files=files).status, Passed)


@pytest.mark.parametrize(
    ("scripts", "reason"),
    FrozenList((
        ('other = "tally.shell.cli:main"', "must target"),
        ('other = "tally.__main__:run"', "must target"),
        ('other = "absent.__main__:main"', "has no tracked __main__.py"),
        ('other = "tally.__main__:main"', "share"),
    )),
)
def test_a_script_target_identifies_its_package_wrapper(
    tmp_path: Path,
    scripts: str,
    reason: str,
) -> None:
    files = FrozenOrderedDict.of({
        **SOURCES,
        "pyproject.toml": f"{PROGRAM}{scripts}\n",
    })
    verdict = judged(tmp_path / "project", files=files)
    assert isinstance(verdict.status, Failed)
    assert all(
        finding.path == PurePosixPath("pyproject.toml")
        and reason in finding.message
        and finding.rule == "cli-main"
        for finding in verdict.findings
    )
    assert verdict.findings


@pytest.mark.parametrize(
    "wrapper",
    FrozenList((
        WRAPPER.replace("tally.shell.cli", ".shell.cli"),
        WRAPPER.replace("import main", "import main as main"),
        WRAPPER.replace("import main", "import main, other"),
        WRAPPER.replace("raise SystemExit(main())", "main()"),
        WRAPPER.replace("main())", "main(1))"),
        WRAPPER + "else:\n    pass\n",
        WRAPPER + "\nVERSION = 1\n",
        WRAPPER + "\nif:\n",
    )),
)
def test_a_wrapper_holds_only_the_absolute_import_and_guard(
    tmp_path: Path,
    wrapper: str,
) -> None:
    path = "src/tally/__main__.py"
    files = FrozenOrderedDict.of({**SOURCES, path: wrapper})
    verdict = judged(tmp_path / "project", files=files)
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert finding.path == PurePosixPath(path)
    assert "must contain only" in finding.message


def test_the_guard_outside_a_launcher_names_its_destination(
    tmp_path: Path,
) -> None:
    path = "tally/job.py"
    files = FrozenOrderedDict.of({
        path: 'if "__main__" == __name__:\n    raise SystemExit(0)\n',
    })
    verdict = judged(tmp_path / "project", files=files)
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert finding.path == PurePosixPath(path)
    assert finding.line == 1
    assert "__main__.py" in finding.message


@pytest.mark.parametrize(
    "implementation",
    FrozenList((
        "tally.__main__",
        "tally.missing",
        "foreign.shell",
        "tally.core",
    )),
)
def test_a_wrapper_imports_main_from_the_project_shell(
    tmp_path: Path,
    implementation: str,
) -> None:
    path = "src/tally/__main__.py"
    files = FrozenOrderedDict.of({
        **SOURCES,
        "pyproject.toml": PROGRAM
        + '\n[tool.standards]\npure = ["tally.core"]\n',
        path: WRAPPER.replace("tally.shell.cli", implementation),
        "src/tally/core.py": "def main() -> int:\n    return 0\n",
    })
    verdict = judged(tmp_path / "project", files=files)
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert finding.path == PurePosixPath(path)
    assert f"{implementation!r} is not one" in finding.message
