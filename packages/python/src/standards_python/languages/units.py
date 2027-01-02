from functools import partial
from operator import contains
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from checks.base.exceptions import EXCEPTIONS, NAMES
from checks.base.values import any_match
from checks.plan.end_to_end import SUITE_CONFIG
from checks.plan.units import (
    EXCEPTED,
    Matching,
    PartScope,
    PerCase,
    PerFile,
    PerMutant,
    PerPart,
    Units,
    at_root,
    config_names,
    nearest,
)
from librarian.core.probes import Beside, Listing
from librarian.core.tree import ROOT, Segment
from librarian.core.units import Interface
from std.collections import FrozenList, FrozenOrderedSet
from std.record import amend, to
from std.result import Ok
lazy from checks.plan.declaration import Context
lazy from std.collections import OrderedSequence

from standards_python.languages import workspace
from standards_python.languages.sourced import pyproject_loaded
from standards_python.rules.catalog import PYTEST_MODULES, PYTHON_CODE
from standards_python.rules.commands import UV_RUN
from standards_python.rules.outside_users import USED_BY

PYPROJECT: Final = "pyproject.toml"
LOCK: Final = at_root("uv.lock")
NAMED: Final = nearest(PYPROJECT, "project", "name")
PURE: Final = nearest(PYPROJECT, "tool", "standards", "pure")
INTERFACES: Final = nearest(PYPROJECT, "tool", "standards", "interfaces")
ROLE: Final = at_root(PYPROJECT, "tool", "standards", "role")
PART_ROLE: Final = nearest(PYPROJECT, "tool", "standards", "role")
POLICY: Final = (EXCEPTED, NAMED, ROLE, PART_ROLE)
CONTRACTS: Final = nearest(PYPROJECT, "tool", "importlinter")
RUFF: Final = nearest(PYPROJECT, "tool", "ruff")
RUFF_FILES: Final = (".ruff.toml", "ruff.toml")
RUFF_CONFIGS: Final = config_names(*RUFF_FILES, PYPROJECT)
RUFF_SETTINGS: Final = FrozenList(RUFF, *(nearest(name) for name in RUFF_FILES))
RUFF_ROOT: Final = Listing(directory=ROOT)

FORMAT: Final = Units(
    grain=PerFile(),
    config=RUFF_SETTINGS,
    tool="ruff format",
    configs=RUFF_CONFIGS,
    scans=FrozenList(RUFF_ROOT),
)
LINT: Final = Units(
    config=FrozenList(
        *RUFF_SETTINGS, *POLICY, LOCK, PURE, INTERFACES, CONTRACTS
    ),
    tool="ruff check",
    configs=RUFF_CONFIGS,
    scans=FrozenList(RUFF_ROOT, Beside(name=Segment("__init__.py"))),
)
TYPES: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList(nearest(PYPROJECT, "tool", "basedpyright"), LOCK),
    tool="basedpyright",
    configs=config_names(PYPROJECT),
)
UNUSED: Final = Units(
    config=FrozenList(
        nearest(PYPROJECT, "tool", "vulture"),
        nearest(PYPROJECT, "project", "entry-points"),
        nearest(PYPROJECT, "tool", "standards", "interfaces"),
        nearest(USED_BY.as_posix()),
        ROLE,
        PART_ROLE,
        nearest(EXCEPTIONS.as_posix(), NAMES),
        EXCEPTED,
    ),
)


RECORD_RULES: Final = Units(
    grain=PerPart(scope=PartScope.WHOLE),
    config=FrozenList(
        *POLICY,
        LOCK,
        at_root(PYPROJECT, "tool", "standards", "record_decorators"),
    ),
)

BOOLEAN_RULES: Final = Units(
    grain=RECORD_RULES.grain,
    config=FrozenList(*RECORD_RULES.config, CONTRACTS),
)

SYMBOL_RULES: Final = Units(
    grain=RECORD_RULES.grain,
    config=FrozenList(*RECORD_RULES.config, CONTRACTS, SUITE_CONFIG),
)

FAILURE_OVERLAP: Final = Units(
    grain=SYMBOL_RULES.grain,
    config=FrozenList(*POLICY, *TYPES.config),
    tool=TYPES.tool,
    configs=TYPES.configs,
)


CLI_MAIN: Final = Units(
    grain=PerPart(scope=PartScope.WHOLE),
    config=FrozenList(
        EXCEPTED, nearest(PYPROJECT, "project", "scripts"), CONTRACTS, PURE
    ),
)


SOURCED: Final = Units(grain=PerFile(), config=FrozenList.of(POLICY))


def guarded(context: Context) -> Units:
    return Units(
        grain=PerFile(),
        config=FrozenList(
            *POLICY, CONTRACTS, nearest(PYPROJECT, "tool", "uv", "sources")
        ),
        found=partial(workspace.shared_sources, context),
    )


def purity(context: Context) -> Units:
    return Units(
        grain=PerPart(scope=PartScope.PART),
        config=FrozenList(*POLICY, PURE, CONTRACTS),
        found=partial(workspace.trusted_sources, context),
    )


IMPORTS: Final = Units(config=FrozenList(LOCK), tool="import-linter")


def collected_test(path: PurePosixPath) -> bool:
    return PYTHON_CODE.holds(path) and any_match(path, globs=PYTEST_MODULES)


FIXTURE_TOOLS: Final = nearest(PYPROJECT, "tool", "standards", "test_tools")


TESTS: Final = Units(
    grain=PerCase(files=Matching(wanted=collected_test)),
    config=FrozenList(nearest(PYPROJECT, "tool", "pytest"), FIXTURE_TOOLS),
    tool="pytest",
)


FULL_PYTEST: Final = FrozenList(
    *UV_RUN,
    "--all-packages",
    "python",
    "-m",
    "pytest",
    "-q",
    "-m=",
    "--standards-hypothesis-profile=full",
)


def fixture_modules(command: OrderedSequence[str]) -> FrozenList[str]:
    if command[: len(FULL_PYTEST)] != FULL_PYTEST:
        return FrozenList()
    paths = FrozenList.of(command[len(FULL_PYTEST) :])
    if any(
        arg.startswith(("-", "@")) or not arg.endswith(".py") for arg in paths
    ):
        return FrozenList()
    return paths


def test_units(context: Context) -> Units:
    if not context.commands:
        return TESTS
    match pyproject_loaded(context.project):
        case Ok(manifest):
            options = manifest.tools.pytest_addopts
        case _:
            return TESTS
    separate = FrozenOrderedSet.of(
        path
        for command in context.commands
        for path in fixture_modules(command)
        if f"--ignore={path}" in options
    )
    if not separate:
        return TESTS

    def wanted(path: PurePosixPath) -> bool:
        return collected_test(path) and str(path) not in separate

    return amend(TESTS, to(Units, grain=PerCase(files=Matching(wanted=wanted))))


def mutation(mutable: Iterable[PurePosixPath]) -> Units:
    return Units(
        grain=PerMutant(
            by="test",
            files=Matching(
                wanted=partial(contains, FrozenOrderedSet.of(mutable))
            ),
        ),
        config=FrozenList(
            PURE, nearest(PYPROJECT, "tool", "mutmut"), FIXTURE_TOOLS
        ),
        tool="mutmut",
    )
