from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList

from standards_python.languages.sourced import indexed
from standards_python.rules.chained_get import findings

INDEX: Final = """\
from std.collections import FrozenOrderedDict, FrozenOrderedSet, OrderedMapping
from std.record import record
from typing import Any, Final

type Targets = FrozenOrderedDict[str, FrozenOrderedSet[str]]
type Imports = OrderedMapping[str, Targets]
type Owners = OrderedMapping[str, Imports]
type Recursive = FrozenOrderedDict[str, Recursive]
EMPTY: Final = FrozenOrderedDict[str, FrozenOrderedSet[str]]()
NONE = FrozenOrderedSet[str]()

@record
class Store:
    index: "Imports"
"""


@pytest.mark.parametrize(
    ("body", "reported"),
    FrozenList((
        (
            (
                "def lookup(index: Imports, path: str, name: str):\n"
                "    return index.get(path, EMPTY).get(name, NONE)\n"
            ),
            False,
        ),
        (
            (
                "def lookup(store: Store, path: str, name: str):\n"
                "    return store.index.get(path, EMPTY).get(name, NONE)\n"
            ),
            False,
        ),
        (
            (
                "def lookup(payload):\n"
                "    return payload.get('tools', {}).get('pytest')\n"
            ),
            True,
        ),
        (
            (
                "def lookup(payload: dict[str, dict[str, Any]], tool: str, key: str):\n"
                "    return payload.get(tool, {}).get(key)\n"
            ),
            True,
        ),
        (
            (
                "def lookup(index: Imports):\n"
                "    return index.get('tools', EMPTY).get('pytest', NONE)\n"
            ),
            True,
        ),
        (
            (
                "def lookup(index: Owners, area: str, path: str, name: str):\n"
                "    return index.get(area, {}).get(path, EMPTY).get(name, NONE)\n"
            ),
            False,
        ),
        (
            (
                "def lookup(index: Owners, area: str, path: str, name: str):\n"
                "    return index.get(area, EMPTY).get(path, EMPTY).get(name, NONE)\n"
            ),
            True,
        ),
        (
            (
                "def lookup(payload, args):\n"
                "    return payload.get(*args).get('name')\n"
            ),
            True,
        ),
        (
            (
                "def lookup(index: Recursive, key: str):\n"
                "    return index.get(key, {}).get(key)\n"
            ),
            True,
        ),
        (
            (
                "def lookup(payload: dict[str, object]):\n"
                "    return payload.get('tools', {}).get('pytest')\n"
            ),
            True,
        ),
        (
            (
                "def lookup(index: Imports, path: str, name: str, fallback):\n"
                "    return index.get(path, fallback).get(name)\n"
            ),
            True,
        ),
        (
            (
                "class Future:\n"
                "    def get(self, timeout): ...\n"
                "def lookup(future: Future):\n"
                "    return future.get(timeout=1).get('name')\n"
            ),
            False,
        ),
        (
            (
                "class Future:\n"
                "    def get(self): ...\n"
                "def lookup():\n"
                "    return Future().get().get()\n"
            ),
            False,
        ),
        (
            (
                "def lookup(index: Imports, path: str, name: str):\n"
                "    index = unknown()\n"
                "    return index.get(path, EMPTY).get(name)\n"
            ),
            True,
        ),
    )),
)
def test_decoded_index_and_raw_payloads(body: str, *, reported: bool) -> None:
    tree = parse(f"{INDEX}\n{body}")
    kinds = indexed(tree, PurePosixPath("probe.py"), root=Path.cwd())
    found = FrozenList(findings(tree, kinds=kinds))
    assert bool(found) == reported
    assert all(
        item.scope == "chained-dict-get" and "decode" in item.message
        for item in found
    )


def test_imported_type_alias_and_record(tmp_path: Path) -> None:
    _ = (tmp_path / "index_types.py").write_text(INDEX, encoding="utf-8")
    tree = parse("""\
from index_types import EMPTY, NONE, Store

def lookup(store: Store, path: str, name: str):
    return store.index.get(path, EMPTY).get(name, NONE)
""")
    kinds = indexed(tree, PurePosixPath("probe.py"), root=tmp_path)
    assert FrozenList(findings(tree, kinds=kinds)) == ()
