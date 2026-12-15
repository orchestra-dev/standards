import re
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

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


def conftests(entries: Iterable[Entry]) -> Iterator[str]:
    return (
        entry.path.as_posix()
        for entry in entries
        if entry.path.name == CONFTEST
    )


def release_arguments(conftests: Iterable[str]) -> FrozenList[str]:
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


class ImportEnvironment(Enum):
    LOCKED = auto()
    ISOLATED = auto()


def import_linter(
    pins: Pins, *, environment: ImportEnvironment
) -> FrozenList[str]:
    if environment is ImportEnvironment.LOCKED:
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
    unmutated: Iterable[str],
    *,
    patterns: Iterable[str],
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
