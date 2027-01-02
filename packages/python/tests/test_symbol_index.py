from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

from standards_testkit.helpers import entry, ok
from standards_testkit.shells import context
from standards_testkit.worktrees import tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.python import (
    bool_rules_judged,
    symbol_rules_judged,
)

API: Final = "shared.py"
LOOSE: Final = (
    "from builtins import bool as Flag\n"
    "def normalize(text: str) -> str: return text.strip()\n"
)
REQUIRED: Final = (
    "from builtins import int as Flag\n"
    "def normalize(*, text: str) -> str: return text.strip()\n"
)
USE: Final = (
    "from shared import Flag, normalize\n"
    "def name(debug: Flag) -> str:\n"
    "    return normalize(text='item')\n"
)
FILES: Final = FrozenList.of(map(PurePosixPath, (API, "first.py", "second.py")))


def callers(directory: Path, *, exceptions: str = "") -> Path:
    return tracked_project(
        directory,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            "exceptions.toml": exceptions,
            API: LOOSE,
            "first.py": USE,
            "second.py": USE,
        }),
    )


def test_two_callers_see_changes_to_an_import_on_the_next_check(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    given = context(root)
    symbols = ok(symbol_rules_judged(given, files=FILES))
    booleans = ok(bool_rules_judged(given, files=FILES))
    assert FrozenList.of(
        (str(item.path), item.line, item.rule) for item in symbols.findings
    ) == (
        ("first.py", 3, "positional-single-argument"),
        ("second.py", 3, "positional-single-argument"),
    )
    assert FrozenList.of(
        (str(item.path), item.line, item.rule) for item in booleans.findings
    ) == (
        ("first.py", 2, "bool-parameter"),
        ("second.py", 2, "bool-parameter"),
    )
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    assert not ok(symbol_rules_judged(given, files=FILES)).findings
    assert not ok(bool_rules_judged(given, files=FILES)).findings
    write(root, files=FrozenOrderedDict.of({API: LOOSE}))
    assert ok(symbol_rules_judged(given, files=FILES)) == symbols
    assert ok(bool_rules_judged(given, files=FILES)) == booleans


def test_two_importers_keep_independent_exceptions(tmp_path: Path) -> None:
    waiver = entry("first.py", rule="positional-single-argument") + entry(
        "second.py", rule="bool-parameter"
    )
    root = callers(tmp_path, exceptions=waiver)
    given = context(root)
    [symbol] = ok(symbol_rules_judged(given, files=FILES)).findings
    [boolean] = ok(bool_rules_judged(given, files=FILES)).findings
    assert (symbol.path, symbol.line) == (PurePosixPath("second.py"), 3)
    assert (boolean.path, boolean.line) == (PurePosixPath("first.py"), 2)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    for result in (
        ok(symbol_rules_judged(given, files=FILES)),
        ok(bool_rules_judged(given, files=FILES)),
    ):
        assert result.status == 1
        assert any("matches no finding" in line for line in result.lines)
