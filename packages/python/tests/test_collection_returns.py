from pathlib import Path
from typing import Final
lazy from ast import Module

import pytest
from librarian.shell.python_symbols import symbol_kinds
from std.collections import FrozenList
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import RETURN_THE_STREAM
from standards_python.rules.symbol_rules import file_findings

PREFIX: Final = (
    "from collections.abc import Iterable, Iterator, Mapping, Sequence\n"
    "from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet\n"
    "from std.collections import OrderedMapping, OrderedSequence, OrderedSet\n"
)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        (
            (
                "def names(rows) -> FrozenList[str]:\n"
                "    return FrozenList(row.name for row in rows)"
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
            "def names(rows): return FrozenList([row.name for row in rows])",
            "return an `Iterator`",
        ),
        (
            "def names(rows): return {row.name for row in rows}",
            "`OrderedSet`",
        ),
        (
            "def names(rows): return {row.name: row.value for row in rows}",
            "`Mapping`",
        ),
        (
            "def names(rows): return FrozenOrderedSet(row.name for row in rows)",
            "`OrderedSet`",
        ),
        (
            (
                "def names(rows):\n"
                "    return FrozenOrderedDict((row.name, row.value) for row in rows)"
            ),
            "`Mapping`",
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
                "    return FrozenList(found)"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "import std.collections as collections\n"
                "def names(rows): return collections.FrozenList(row.name for row in rows)"
            ),
            "return an `Iterator`",
        ),
        (
            (
                "from std.collections import FrozenList as Snapshot\n"
                "def names(rows): return Snapshot(row.name for row in rows)"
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
            "`Mapping`",
        ),
        (
            (
                "def unique(rows):\n"
                "    found = set()\n"
                "    for row in rows:\n"
                "        found.add(row.name)\n"
                "    return found"
            ),
            "`OrderedSet`",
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
                "def names(rows) -> Sequence[str]:\n"
                "    return FrozenList(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> OrderedSequence[str]:\n"
                "    return FrozenList(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> OrderedSet[str]:\n"
                "    return FrozenOrderedSet(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> Mapping[str, int]:\n"
                "    return FrozenOrderedDict((row.name, row.value) for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> OrderedMapping[str, int]:\n"
                "    return FrozenOrderedDict((row.name, row.value) for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> Item:\n"
                "    return Item(tags=FrozenList(row.name for row in rows))"
            ),
            "",
        ),
        (
            (
                "def names(rows) -> tuple[int, FrozenList[str]]:\n"
                "    return 1, FrozenList(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(path):\n"
                "    with path.open() as source:\n"
                "        return FrozenList(line.strip() for line in source)"
            ),
            "",
        ),
        (
            (
                "def names(rows):\n"
                "    try:\n"
                "        return FrozenList(row.name for row in rows)\n"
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
                "    def names(self): return FrozenList(row.name for row in self.rows)"
            ),
            "",
        ),
        (
            (
                "class FrozenList:\n"
                "    pass\n"
                "def names(rows): return FrozenList(row.name for row in rows)"
            ),
            "",
        ),
        (
            (
                "def names(rows):\n"
                "    FrozenList = Render\n"
                "    return FrozenList(row.name for row in rows)"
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
                "def names(rows): return FrozenList(row.name for row in rows)"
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
    )),
)
def test_collection_return_contract(
    tmp_path: Path, text: str, expected: str
) -> None:
    def indexed(tree: Module, path: str) -> SymbolKinds:
        return symbol_kinds(tree, file=tmp_path / path, root=tmp_path)

    found = FrozenList(
        item.message
        for item in file_findings(
            tmp_path, path="app.py", text=PREFIX + text, index=indexed
        )
        if item.scope == RETURN_THE_STREAM
    )
    if expected:
        (message,) = found
        assert expected in message
    else:
        assert found == ()
