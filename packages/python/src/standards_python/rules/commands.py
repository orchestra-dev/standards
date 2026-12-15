import re
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Sequence

from std.collections import FrozenList
lazy from checks.base.git_index import Entry
lazy from checks.base.pins import Pins

CONFTEST: Final = "conftest.py"
FULL_PROFILE: Final = re.compile(r'register_profile\(\s*"full"')
IMPORTS: Final = (
    "from importlib.metadata import version\n"
    "from sys import argv\n"
    "from importlinter.cli import lint_imports_command\n"
    "actual = version('import-linter')\n"
    "if actual != argv[1]:\n"
    "    raise SystemExit(f'import-linter {actual} differs from the expected "
    "version {argv[1]}. Update the project lockfile to match the Standards uv.lock.')\n"
    "del argv[1]\n"
    "lint_imports_command()"
)
UV_RUN: Final = FrozenList(("uv", "run", "--frozen", "-q"))
MUTMUT_RUNNER: Final = str(
    PurePosixPath(__file__).parent.parent / "languages" / "mutmut_runner.py",
)


def conftests(entries: Sequence[Entry]) -> FrozenList[str]:
    return FrozenList(
        entry.path
        for entry in entries
        if PurePosixPath(entry.path).name == CONFTEST
    )


def release_arguments(conftests: Sequence[str]) -> FrozenList[str]:
    profiled = any(
        FULL_PROFILE.search(line)
        for text in conftests
        for line in text.splitlines()
    )
    return FrozenList((
        "-m",
        "",
        *(("--hypothesis-profile=full",) if profiled else ()),
    ))


def import_linter(pins: Pins, *, locked: bool) -> FrozenList[str]:
    if locked:
        return FrozenList((
            *UV_RUN,
            "python",
            "-c",
            IMPORTS,
            pins.IMPORT_LINTER,
        ))
    return FrozenList((
        "uvx",
        "-q",
        "--from",
        f"import-linter=={pins.IMPORT_LINTER}",
        "lint-imports",
    ))


def mutmut_run(
    unmutated: Sequence[str],
    *,
    patterns: Sequence[str],
    jobs: int,
    plugin: str | None = None,
    coverage: str | None = None,
) -> FrozenList[str]:
    names = ("--max-children", str(jobs), *patterns)
    return FrozenList((
        *UV_RUN,
        "python",
        MUTMUT_RUNNER,
        *(("--plugin", plugin) if plugin is not None else ()),
        *(("--coverage", coverage) if coverage is not None else ()),
        *unmutated,
        "--",
        *names,
    ))
