from standards_testkit.helpers import PINS, pinned
from std.collections import FrozenOrderedDict

from standards_python.rules.commands import (
    IMPORTS,
    ImportEnvironment,
    import_linter,
)


def test_import_linter_runs_in_the_locked_environment() -> None:
    assert import_linter(PINS, environment=ImportEnvironment.LOCKED) == (
        "uv",
        "run",
        "--frozen",
        "-q",
        "python",
        "-c",
        IMPORTS,
        PINS.IMPORT_LINTER,
    )


def test_import_linter_without_a_lock_runs_the_pinned_tool() -> None:
    pins = pinned(FrozenOrderedDict.of({"IMPORT_LINTER": "2.5"}))
    assert import_linter(pins, environment=ImportEnvironment.ISOLATED) == (
        "uvx",
        "-q",
        "--from",
        "import-linter==2.5",
        "lint-imports",
    )
