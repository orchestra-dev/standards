from pathlib import Path, PurePosixPath
from typing import Final
lazy from ast import Module

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import RETURN_THE_STREAM
from standards_python.rules.collection_returns import (
    without_duplicate_loop_findings,
)
from standards_python.rules.symbol_rules import run

PREFIX: Final = (
    "from collections.abc import Iterable, Iterator\n"
    "from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet\n"
    "from std.collections import OrderedMapping, OrderedSequence, OrderedSet\n"
)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList(
        (
            (
                "def names(rows) -> FrozenList[str]:\n"
                "    return FrozenList.of(row.name for row in rows)"
            ),
            "return an `Iterator`",
        ),
        (
            "def names(rows): return [row.name for row in rows]",
            "return an `Iterator`",
        ),
        (
            "def names(rows): return tuple(row.name for row in rows)",
            "return an `Iterator`",
        ),
        (
            "def names(rows): return list(row.name for row in rows)",
            "return an `Iterator`",
        ),
        (
            "def names(rows): return FrozenList.of([row.name for row in rows])",
            "return an `Iterator`",
        ),
        (
            "def names(rows): return {row.name for row in rows}",
            "`std.collections.OrderedSet`",
        ),
        (
            "def names(rows): return {row.name: row.value for row in rows}",
            "`std.collections.OrderedMapping`",
        ),
        (
            "def names(rows): return FrozenOrderedSet.of(row.name for row in rows)",
            "`std.collections.OrderedSet`",
        ),
        (
            (
                "def names(rows):\n"
                "    return FrozenOrderedDict.of_pairs((row.name, row.value) for row in rows)"
            ),
            "`std.collections.OrderedMapping`",
        ),
        (
            (
                "def names(rows):\n"
                "    found = []\n"
                "    for row in rows:\n"
                "        found.append(row.name)\n"
                "    return found"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "def names(rows):\n"
                "    found = []\n"
                "    for row in rows:\n"
                "        found.append(row.name)\n"
                "    return FrozenList.of(found)"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "import std.collections as collections\n"
                "def names(rows): return collections.FrozenList.of(row.name for row in rows)"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "from std.collections import FrozenList as Snapshot\n"
                "def names(rows): return Snapshot.of(row.name for row in rows)"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "from builtins import list as collect\n"
                "def names(rows): return collect(row.name for row in rows)"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "def indexed(rows):\n"
                "    found = {}\n"
                "    for row in rows:\n"
                "        found[row.name] = row.value\n"
                "    return found"
            ),
            "`std.collections.OrderedMapping`",
        ),
        (
            (
                "def unique(rows):\n"
                "    found = set()\n"
                "    for row in rows:\n"
                "        found.add(row.name)\n"
                "    return found"
            ),
            "`std.collections.OrderedSet`",
        ),
        (
            "def names(rows) -> Iterator[str]: return (row.name for row in rows)",
            "",
        ),
        (
            (
                "def names(rows) -> Iterator[str]:\n"
                "    for row in rows:\n"
                "        yield row.name"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> OrderedSequence[str]:\n"
                "    return FrozenList.of(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> OrderedSet[str]:\n"
                "    return FrozenOrderedSet.of(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> OrderedMapping[str, int]:\n"
                "    return FrozenOrderedDict.of_pairs((row.name, row.value) for row in rows)"
            ),
            "",
        ),
        (
            (
                "from std.record import record\n"
                "@record\n"
                "class Item:\n"
                "    tags: FrozenList[str]\n"
                "def names(rows) -> Item:\n"
                "    return Item(tags=FrozenList.of(row.name for row in rows))"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> tuple[int, FrozenList[str]]:\n"
                "    return 1, FrozenList.of(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(path):\n"
                "    with path.open() as source:\n"
                "        return FrozenList.of(line.strip() for line in source)"
            ),
            "",
        ),
        (
            (
                "def names(rows):\n"
                "    try:\n"
                "        return FrozenList.of(row.name for row in rows)\n"
                "    except AttributeError:\n"
                "        return ()"
            ),
            "",
        ),
        (
            (
                "from typing import override\n"
                "class Child(Base):\n"
                "    @override\n"
                "    def names(self): return FrozenList.of(row.name for row in self.rows)"
            ),
            "",
        ),
        (
            (
                "class FrozenList:\n"
                "    pass\n"
                "def names(rows): return FrozenList.of(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows):\n"
                "    FrozenList = Render\n"
                "    return FrozenList.of(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def tuple(rows): pass\n"
                "def names(rows): return tuple(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "from vendor import FrozenList\n"
                "def names(rows): return FrozenList.of(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows):\n"
                "    found = []\n"
                "    for row in rows:\n"
                "        found.append(row.name)\n"
                "    return cached"
            ),
            "",
        ),
    ),
)
def test_collection_return_contract(
    tmp_path: Path,
    text: str,
    expected: str,
) -> None:
    def indexed(tree: Module, path: PurePosixPath) -> SymbolKinds:
        return symbol_kinds(tree, file=tmp_path / path, root=tmp_path)

    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({PurePosixPath("app.py"): PREFIX + text}),
        exceptions=load(None),
        index=indexed,
    )
    found = FrozenList.of(
        item.message
        for item in outcome.findings
        if item.rule == RETURN_THE_STREAM
    )
    if expected:
        [message] = found
        assert expected in message
    else:
        assert found == ()


def test_an_accumulator_report_replaces_only_its_overlapping_loop(
    tmp_path: Path,
) -> None:
    def indexed(tree: Module, path: PurePosixPath) -> SymbolKinds:
        return symbol_kinds(tree, file=tmp_path / path, root=tmp_path)

    path = "app.py"
    text = PREFIX + (
        "def names(rows) -> FrozenList[str]:\n"
        "    found = []\n"
        "    for row in rows:\n"
        "        if row.active:\n"
        "            if row.ready:\n"
        "                found.append(row.name)\n"
        "    return FrozenList.of(found)\n"
        "def retained(rows) -> OrderedSequence[str]:\n"
        "    found = []\n"
        "    for row in rows:\n"
        "        if row.active:\n"
        "            if row.ready:\n"
        "                found.append(row.name)\n"
        "    return FrozenList.of(found)\n"
    )
    hits = FrozenList.of(
        Match(
            path=PurePosixPath(path),
            line=line,
            column=4,
            rule="yield-the-stream",
            message="old loop message",
            item=UNNAMED,
        )
        for line in (6, 13)
    )
    retained = without_duplicate_loop_findings(
        hits,
        sources=FrozenOrderedDict.of({PurePosixPath(path): text}),
        index=indexed,
    )
    assert FrozenList.of(item.line for item in retained) == (13,)
