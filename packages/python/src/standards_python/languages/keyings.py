from functools import partial
from operator import contains
from typing import Final
lazy from collections.abc import Sequence

from checks.base.exceptions import EXCEPTIONS, NAMES
from checks.base.values import any_match
from checks.plan.reads import (
    EXCEPTED,
    INFERRED,
    TYPED,
    Body,
    Claims,
    Companions,
    Config,
    Corpus,
    Covered,
    Grain,
    LockedImports,
    Matching,
    ModuleBody,
    Nearest,
    PathKeyed,
    Reading,
    Signatures,
    TestRuns,
    Users,
    nearest,
    setting_path,
)
from librarian.core.tree import Segment
from std.collections import FrozenList, FrozenOrderedSet
lazy from checks.plan.declaration import Context

from standards_python.languages import workspace
from standards_python.rules.catalog import PYTEST_MODULES, PYTHON_CODE

PYPROJECT: Final = Nearest(name=Segment("pyproject.toml"))
RUFF: Final = setting_path("tool", "ruff")
PER_FILE_IGNORES: Final = setting_path(
    "tool", "ruff", "lint", "per-file-ignores"
)


def pyproject(*names: str) -> Config:
    return Config(
        file=PYPROJECT, under=setting_path(*names), without=FrozenList()
    )


NAMED: Final = pyproject("project", "name")
PURE: Final = pyproject("tool", "standards", "pure")
CONTRACTS: Final = pyproject("tool", "importlinter")

FORMAT: Final = Claims(
    grain=Grain.FILE,
    readings=FrozenList((
        Body(),
        Config(
            file=PYPROJECT,
            under=RUFF,
            without=FrozenList((setting_path("tool", "ruff", "lint"),)),
        ),
    )),
)
LINT: Final = Claims(
    grain=Grain.SYMBOL,
    readings=FrozenList((
        Body(),
        ModuleBody(),
        Config(
            file=PYPROJECT,
            under=RUFF,
            without=FrozenList((
                PER_FILE_IGNORES,
                setting_path("tool", "ruff", "format"),
            )),
        ),
        PathKeyed(file=PYPROJECT, under=PER_FILE_IGNORES),
        EXCEPTED,
        NAMED,
        PURE,
        CONTRACTS,
    )),
)
TYPES: Final = Claims(
    grain=Grain.SYMBOL,
    readings=FrozenList((
        Body(),
        ModuleBody(),
        Signatures(kinds=TYPED, hops=INFERRED),
        LockedImports(),
        pyproject("tool", "basedpyright"),
    )),
)
UNUSED: Final = Claims(
    grain=Grain.SYMBOL,
    readings=FrozenList((
        Body(),
        Users(),
        pyproject("tool", "vulture"),
        pyproject("project", "entry-points"),
        pyproject("tool", "standards", "interfaces"),
        Config(
            file=nearest(EXCEPTIONS),
            under=setting_path(NAMES),
            without=FrozenList(),
        ),
        EXCEPTED,
    )),
)


def sourced(*readings: Reading) -> Claims:
    return Claims(
        grain=Grain.SYMBOL,
        readings=FrozenList((Body(), ModuleBody(), EXCEPTED, NAMED, *readings)),
    )


SOURCED: Final = sourced()


def guarded(context: Context) -> Claims:
    return sourced(
        CONTRACTS,
        pyproject("tool", "uv", "sources"),
        Companions(find=partial(workspace.shared_companions, context)),
    )


def purity(context: Context) -> Claims:
    return sourced(
        PURE,
        CONTRACTS,
        Companions(find=partial(workspace.trusted_companions, context)),
    )


IMPORTS: Final = Corpus(readings=FrozenList((Body(),)))


def collected_test(path: str) -> bool:
    return PYTHON_CODE.holds(path) and any_match(path, globs=PYTEST_MODULES)


TESTS: Final = TestRuns(files=Matching(wanted=collected_test))


def mutation(mutable: Sequence[str]) -> Covered:
    return Covered(
        readings=FrozenList((
            EXCEPTED,
            PURE,
            pyproject("tool", "mutmut"),
            pyproject("tool", "pytest"),
        )),
        files=Matching(wanted=partial(contains, FrozenOrderedSet(mutable))),
    )
