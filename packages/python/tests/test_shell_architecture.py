from pathlib import PurePosixPath
from typing import Final

from standards_python.rules.shell_architecture import inspect_shell
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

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
        sources=FrozenOrderedDict.of_pairs(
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
        sources=FrozenOrderedDict.of_pairs(
            (PurePosixPath(path), text) for path, text in files.items()
        ),
    )
    assert FrozenList.of(
        str(found.path) for found in result.findings
    ) == FrozenList(
        "src/sample/a/shell/application.py",
        "src/sample/a/shell/infrastructure/shared/files.py",
        "src/sample/b/shell/interfaces/cli.py",
    )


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


def test_commands_belong_in_a_process_store_even_when_awaited() -> None:
    lines = findings(
        FrozenOrderedDict.of({
            "src/sample/shell/interfaces/cli.py": (
                "from asyncio import create_subprocess_exec as launch\n"
                "from os import system as invoke\n"
                "async def main(argv):\n"
                "    await launch(*argv)\n"
                "    invoke(command)\n"
            ),
        })
    )
    for api in ("asyncio.create_subprocess_exec", "os.system"):
        assert any(api in line and "process store" in line for line in lines)
