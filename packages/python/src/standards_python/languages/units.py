from functools import partial
from operator import contains
from typing import Final
lazy from collections.abc import Iterable

from checks.base.exceptions import EXCEPTIONS, NAMES
from checks.base.values import any_match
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
    nearest,
)
from librarian.core.units import Interface
from std.collections import FrozenList, FrozenOrderedSet
lazy from checks.plan.declaration import Context

from standards_python.languages import workspace
from standards_python.rules.catalog import PYTEST_MODULES, PYTHON_CODE

PYPROJECT: Final = "pyproject.toml"
LOCK: Final = at_root("uv.lock")
NAMED: Final = nearest(PYPROJECT, "project", "name")
PURE: Final = nearest(PYPROJECT, "tool", "standards", "pure")
ROLE: Final = at_root(PYPROJECT, "tool", "standards", "role")
PART_ROLE: Final = nearest(PYPROJECT, "tool", "standards", "role")
CONTRACTS: Final = nearest(PYPROJECT, "tool", "importlinter")
RUFF: Final = nearest(PYPROJECT, "tool", "ruff")

FORMAT: Final = Units(
    grain=PerFile(),
    config=FrozenList((RUFF,)),
    tool="ruff format",
)
LINT: Final = Units(
    config=FrozenList((
        RUFF,
        EXCEPTED,
        NAMED,
        PURE,
        CONTRACTS,
        ROLE,
        PART_ROLE,
    )),
    tool="ruff check",
)
TYPES: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((nearest(PYPROJECT, "tool", "basedpyright"), LOCK)),
    tool="basedpyright",
)
UNUSED: Final = Units(
    config=FrozenList((
        nearest(PYPROJECT, "tool", "vulture"),
        nearest(PYPROJECT, "project", "entry-points"),
        nearest(PYPROJECT, "tool", "standards", "interfaces"),
        nearest(EXCEPTIONS, NAMES),
        EXCEPTED,
    )),
)


SYMBOL_RULES: Final = Units(
    grain=PerPart(scope=PartScope.WHOLE),
    config=FrozenList((
        EXCEPTED,
        NAMED,
        LOCK,
        at_root(PYPROJECT, "tool", "standards", "record_decorators"),
    )),
)

BOOLEAN_RULES: Final = Units(
    grain=SYMBOL_RULES.grain,
    config=FrozenList((*SYMBOL_RULES.config, CONTRACTS)),
)


SOURCED: Final = Units(grain=PerFile(), config=FrozenList((EXCEPTED, NAMED)))


def guarded(context: Context) -> Units:
    return Units(
        grain=PerFile(),
        config=FrozenList((
            EXCEPTED,
            NAMED,
            CONTRACTS,
            nearest(PYPROJECT, "tool", "uv", "sources"),
        )),
        found=partial(workspace.shared_sources, context),
    )


def purity(context: Context) -> Units:
    return Units(
        grain=PerFile(),
        config=FrozenList((EXCEPTED, NAMED, PURE, CONTRACTS)),
        found=partial(workspace.trusted_sources, context),
    )


IMPORTS: Final = Units(config=FrozenList((LOCK,)), tool="import-linter")


def collected_test(path: str) -> bool:
    return PYTHON_CODE.holds(path) and any_match(path, globs=PYTEST_MODULES)


TESTS: Final = Units(
    grain=PerCase(files=Matching(wanted=collected_test)),
    config=FrozenList((nearest(PYPROJECT, "tool", "pytest"),)),
    tool="pytest",
)


def mutation(mutable: Iterable[str]) -> Units:
    return Units(
        grain=PerMutant(
            by="test",
            files=Matching(wanted=partial(contains, FrozenOrderedSet(mutable))),
        ),
        config=FrozenList((PURE, nearest(PYPROJECT, "tool", "mutmut"))),
        tool="mutmut",
    )
