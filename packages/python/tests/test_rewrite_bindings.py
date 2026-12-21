from pathlib import Path
from typing import Final

from checks.base.exceptions import RULES
from checks.base.values import Passed
from checks.cli import host
from checks.runtime.adapters import completed
from checks.runtime.fixing import fixed
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.helpers import entry
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import held, tracked_project
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages import python

FROZEN: Final = "from std.collections import FrozenList\n"
TYPING: Final = "from typing import Final\n"
PREAMBLE: Final = (
    "#!/usr/bin/env python3\n"
    "# coding: utf-8\n"
    '"""Hälsning."""\n'
    "from __future__ import annotations\n"
)
FUNCTION: Final = "def sample(items):\n    return tuple(items)\n"
EXPECTED: Final = "def sample(items):\n    return FrozenList(items)\n"
UNTOUCHED: Final = FrozenOrderedDict.of({
    "marked.py": "\ufeffdef pack(items): return 'å', tuple(tuple(items))\n",
    "chained.py": "def pack(items): return list(tuple(items))\n",
    "tupled.py": "def pack(items): return tuple(tuple(items))\n",
    "frozen.py": FROZEN + "def pack(items): return FrozenList(tuple(items))\n",
    "aliased.py": "from std.collections import FrozenList as Values\n"
    + FUNCTION,
    "shadowed.py": "def sample(items, tuple): return tuple(items)\n",
    "conflict.py": "def sample(items, FrozenList): return list(items)\n",
    "foreign.py": "from other import FrozenList\n" + FUNCTION,
    "another.py": "from other import Final\nLIMIT = 3\n",
    "ambiguous.py": "from unknown import *\n" + FUNCTION,
    "ignored.py": FUNCTION,
    "excepted.py": "def defaults(): return [1]\n",
    "vendor.py": "import pytest\npytest.main([])\n",
    "constant.py": "class Thing: ...\n",
    "typing_only.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from std.collections import FrozenList\n"
    + FUNCTION,
})
CHANGED: Final = FrozenOrderedDict.of({
    "initial.py": "def pack(i): return [i]\n",
    "multi.py": "def pack(items): return [[items], [tuple(items)]]\n",
    "nested.py": "def pack(items): return [[x] for x in items]\n",
    "marker.py": "\ufeffNAMES = [7]\n",
    "values.py": "VALUES = [1]\n",
    "named.py": "def sample(items): return list(items)\n",
    "existing.py": FROZEN + FUNCTION,
    "future.py": PREAMBLE + FUNCTION,
    "limit.py": "LIMIT = 3\n",
    "bare.py": FUNCTION,
})


def test_fixes_bind_names_and_leave_collisions_for_review(
    tmp_path: Path,
) -> None:
    project = tracked_project(
        tmp_path / "project",
        files=UNTOUCHED
        | CHANGED
        | FrozenOrderedDict.of({
            "exceptions.toml": entry("ignored.py", rule="variadic-tuple")
            + entry("excepted.py", rule="immutable-literals")
        }),
    )
    given = shells.real(project, tools=SUBPROCESSES)
    checks = completed(python.checks(given))
    (rules,) = (check for check in checks if check.name == RULES)
    shell = shells.shell(
        project, tools=given.tools, environment=given.environment
    )
    runner = host(shell, pins=given.pins)
    first = fixed(runner, context=given, check=rules)
    assert first.verdict.status == Passed(), first.log
    assert first.changed == FrozenOrderedSet(CHANGED)
    assert_sources(project)
    (lint,) = (check for check in checks if check.name == "lint")
    assert not FrozenList(
        issue
        for issue in ran(lint, given=given).findings
        if issue.rule in {"F811", "F821"}
    )
    again = fixed(runner, context=given, check=rules)
    assert again.verdict.status == Passed(), again.log
    assert not again.changed


def assert_sources(project: Path) -> None:
    for name, text in UNTOUCHED.items():
        assert held(project / name) == text
    assert (
        held(project / "initial.py")
        == FROZEN + "def pack(i): return FrozenList((i,))\n"
    )
    assert held(project / "bare.py") == FROZEN + EXPECTED
    assert held(project / "future.py") == PREAMBLE + FROZEN + EXPECTED
    assert held(project / "existing.py") == FROZEN + EXPECTED
    assert held(project / "limit.py") == TYPING + "LIMIT: Final = 3\n"
    assert (
        held(project / "values.py")
        == TYPING + FROZEN + "VALUES: Final = FrozenList((1,))\n"
    )
    assert (
        held(project / "multi.py")
        == FROZEN
        + "def pack(items): return FrozenList((FrozenList((items,)), FrozenList((FrozenList(items),))))\n"
    )
    assert (
        held(project / "nested.py")
        == FROZEN
        + "def pack(items): return FrozenList(FrozenList((x,)) for x in items)\n"
    )
    assert (project / "marker.py").read_bytes() == (
        "\ufeff" + TYPING + FROZEN + "NAMES: Final = FrozenList((7,))\n"
    ).encode()
