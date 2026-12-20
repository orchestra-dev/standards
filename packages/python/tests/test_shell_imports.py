from pathlib import Path
from sys import executable

import pytest
from checks.runtime.adapters import completed
from checks.runtime.process import run
from standards_testkit import verdicts
from standards_testkit.shells import context
from standards_testkit.worktrees import tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages.python import STANDARD, checks


@pytest.mark.parametrize(
    ("edited", "statement", "broken"),
    FrozenList((
        (
            "shell/interfaces/cli.py",
            "from app.shell.infrastructure import checkout",
            "interfaces reach infrastructure only through the application",
        ),
        (
            "shell/application.py",
            "from app.shell.interfaces import cli",
            "nothing below the interfaces imports them",
        ),
        (
            "shell/infrastructure/checkout.py",
            "from app.shell import application",
            "infrastructure never calls the application",
        ),
        (
            "shell/application.py",
            "from app.shell.infrastructure import shared",
            "the application reaches shared infrastructure only through stores",
        ),
        (
            "shell/infrastructure/shared/files.py",
            "from app import core",
            "shared infrastructure has no domain vocabulary",
        ),
        (
            "shell/infrastructure/shared/files.py",
            "from app.shell.infrastructure import checkout",
            "stores stand alone",
        ),
        (
            "shell/infrastructure/checkout.py",
            "from app.shell.infrastructure import index",
            "stores stand alone",
        ),
        (
            "shell/infrastructure/checkout.py",
            "from app.shell.infrastructure import shared",
            "",
        ),
        ("shell/infrastructure/checkout.py", "", ""),
    )),
)
def test_shipped_import_contracts(
    tmp_path: Path,
    *,
    edited: str,
    statement: str,
    broken: str,
) -> None:
    profile = STANDARD.read_text(encoding="utf-8")
    fixture = FrozenOrderedDict.of({
        "app/__init__.py": "",
        "app/core.py": "",
        "app/shell/__init__.py": "",
        "app/shell/interfaces/__init__.py": "",
        "app/shell/interfaces/cli.py": "from app.shell import application\n",
        "app/shell/application.py": "from app.shell.infrastructure import checkout\n",
        "app/shell/infrastructure/__init__.py": "",
        "app/shell/infrastructure/checkout.py": "from app.shell.infrastructure.shared import files\n",
        "app/shell/infrastructure/index.py": "",
        "app/shell/infrastructure/shared/__init__.py": "",
        "app/shell/infrastructure/shared/files.py": "",
        "pyproject.toml": profile,
    })
    write(
        tmp_path,
        files=fixture
        | FrozenOrderedDict.of({f"app/{edited}": statement + "\n"}),
    )
    result = run(
        executable,
        "-c",
        "import sys; sys.path.insert(0, sys.argv.pop(1)); from importlinter.cli import lint_imports_command; lint_imports_command()",
        str(tmp_path),
        "--no-cache",
        cwd=str(tmp_path),
    )
    if broken:
        assert result.returncode == 1
        assert f"{broken} BROKEN" in result.stdout
    else:
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("container", FrozenList(("sample", "sample.tools")))
def test_imports_check_reports_path_scoped_io_and_shared_ownership(
    tmp_path: Path,
    *,
    container: str,
) -> None:
    shell = f"src/{container.replace('.', '/')}/shell"
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": STANDARD
            .read_text(encoding="utf-8")
            .replace('root_package = "app"', 'root_package = "sample"')
            .replace('containers = ["app"]', f'containers = ["{container}"]'),
            f"{shell}/interfaces/cli.py": "def main():\n    return open('a')\n",
            f"{shell}/infrastructure/shared/unused.py": "",
        }),
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    given = context(root, logs=logs)
    (check,) = (
        check for check in completed(checks(given)) if check.name == "imports"
    )
    verdict = verdicts.ran(check, given=given)
    assert FrozenOrderedSet(
        found.rule for found in verdict.findings
    ) == FrozenOrderedSet(("shell-layer-io", "shared-stores"))
