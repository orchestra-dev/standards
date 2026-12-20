from pathlib import Path, PurePosixPath
from sys import executable
from typing import Final

import pytest
from checks.runtime.process import run
from checks.runtime.runner import completed
from standards_testkit import verdicts
from standards_testkit.shells import context
from standards_testkit.worktrees import tracked_project, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)

from standards_python.languages.python import HOME, checks
from standards_python.rules.shell_architecture import inspect_shell
from tests.texts import loaded

PROFILE: Final = """
[tool.importlinter]
root_package = "sample"
[[tool.importlinter.contracts]]
name = "core is the bottom layer"
type = "layers"
containers = ["sample"]
layers = ["(__main__)", "shell", "core"]
exhaustive = true
"""


def findings(files: OrderedMapping[str, str]) -> OrderedSequence[str]:
    result = inspect_shell(
        loaded(PROFILE),
        sources=FrozenOrderedDict(
            (PurePosixPath(path), text) for path, text in files.items()
        ),
    )
    return result.lines


def test_application_blocks_aliased_environment_and_async_file_io() -> None:
    lines = findings(
        FrozenOrderedDict.of({
            "src/sample/shell/application/use_case.py": (
                "from os import environ as config\nfrom pathlib import Path as P\n"
                "async def apply(path: P):\n    return config.get('K'), path.read_text()\n"
            ),
        })
    )
    assert any("os.environ" in line and "interface" in line for line in lines)
    assert any("read_text" in line and "file store" in line for line in lines)


def test_interfaces_use_process_inputs_but_delegate_database_and_subprocess_io() -> (
    None
):
    lines = findings(
        FrozenOrderedDict.of({
            "src/sample/shell/interfaces/cli.py": (
                "import os\nimport sys\nfrom sqlite3 import connect as database\n"
                "from subprocess import run as launch\n"
                "def main():\n    print(sys.argv, os.environ)\n"
                "    return database(':memory:'), launch(())\n"
            ),
            "src/sample/shell/infrastructure/checkout.py": "def read():\n    return open('x')\n",
        })
    )
    assert any(
        "sqlite3.connect" in line and "database store" in line for line in lines
    )
    assert any(
        "subprocess.run" in line and "process store" in line for line in lines
    )
    assert all(
        "os.environ" not in line
        and "builtins.print" not in line
        and "checkout.py" not in line
        for line in lines
    )


def test_shared_helper_counts_owning_stores_and_relative_imports() -> None:
    helper = "src/sample/shell/infrastructure/shared/files.py"
    one = FrozenOrderedDict.of({
        helper: "",
        "src/sample/shell/infrastructure/shared/unused.py": "",
        "src/sample/shell/infrastructure/checkout/__init__.py": "from ..shared import files\n",
        "src/sample/shell/infrastructure/checkout/extra.py": "from ..shared.files import read\n",
    })
    assert any(
        "files.py" in line and "checkout" in line for line in findings(one)
    )
    assert any(
        "unused.py" in line and "remove" in line for line in findings(one)
    )
    two = one | FrozenOrderedDict.of({
        "src/sample/shell/infrastructure/index.py": "from .shared.files import read\n",
    })
    assert all("files.py" not in line for line in findings(two))


def test_only_the_declared_shell_containers_count_their_own_stores() -> None:
    profile = PROFILE.replace(
        'containers = ["sample"]',
        'containers = ["sample.a", "sample.b", "sample.a", "samples.c"]',
    )
    files = FrozenOrderedDict.of({
        "src/sample/shell/application.py": "print('root')",
        "src/samples/c/shell/application.py": "print('different root')",
        "src/sample/a/shell/application.py": "print('a')",
        "src/sample/b/shell/interfaces/cli.py": "open('file')",
        "src/sample/a/shell/infrastructure/shared/files.py": "",
        "src/sample/b/shell/infrastructure/shared/files.py": "",
        "src/sample/a/shell/infrastructure/checkout.py": "from .shared import files",
        "src/sample/b/shell/infrastructure/checkout.py": "from .shared import files",
        "src/sample/b/shell/infrastructure/index.py": "from .shared import files",
    })
    result = inspect_shell(
        loaded(profile),
        sources=FrozenOrderedDict(
            (PurePosixPath(path), text) for path, text in files.items()
        ),
    )
    assert FrozenList(
        str(found.path) for found in result.findings
    ) == FrozenList((
        "src/sample/a/shell/application.py",
        "src/sample/a/shell/infrastructure/shared/files.py",
        "src/sample/b/shell/interfaces/cli.py",
    ))


def test_a_multi_root_part_checks_each_exhaustive_shell() -> None:
    profile = PROFILE.replace(
        'root_package = "sample"', 'root_packages = ["sample", "other"]'
    ).replace('containers = ["sample"]', 'containers = ["sample", "other"]')
    result = inspect_shell(
        loaded(profile),
        sources=FrozenOrderedDict.of({
            PurePosixPath("src/sample/shell/application.py"): "print('sample')",
            PurePosixPath("src/other/shell/application.py"): "print('other')",
        }),
    )
    assert len(result.findings) == 2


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
    profile = (HOME / "config" / "pyproject.toml").read_text(encoding="utf-8")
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
            "pyproject.toml": PROFILE.replace(
                'containers = ["sample"]', f'containers = ["{container}"]'
            ),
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
