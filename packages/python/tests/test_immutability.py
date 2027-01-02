from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base.schema import EMPTY_MAPPING
from standards_python.languages.sourced import indexed
from standards_python.rules.immutability import run
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
lazy from checks.base.values import Outcome

SEQUENCE: Final = "accept `OrderedSequence[T]` for reads and use `FrozenList[T]` for frozen values"
MAPPING: Final = "accept `OrderedMapping[K, V]` for reads and use `FrozenOrderedDict[K, V]` for frozen values"
UNORDERED: Final = "promises no order; fix: use OrderedSet or OrderedCollection from std.collections"
HASHED: Final = "iterates in hash order, which changes per process; fix: use FrozenOrderedSet"


def checked(
    paths: Iterable[PurePosixPath],
    texts: OrderedMapping[str, str],
) -> Outcome:
    exceptions = load(texts.get("exceptions.toml"))
    index = partial(indexed, root=Path.cwd())
    return run(
        FrozenOrderedDict.of_pairs(
            (path, texts.get(path.as_posix(), "")) for path in paths
        ),
        exceptions=exceptions,
        index=index,
    )


def findings(
    source: str,
    exceptions: str | None = None,
) -> OrderedSequence[str]:
    texts = FrozenOrderedDict.of({
        "m.py": source,
        **(
            FrozenOrderedDict.of({"exceptions.toml": exceptions})
            if exceptions is not None
            else EMPTY_MAPPING
        ),
    })
    outcome = checked((PurePosixPath("m.py"),), texts)
    assert_lines_name_the_fix(
        FrozenList.of(
            line for line in outcome.lines[:-1] if line.startswith("m.py:")
        ),
    )
    return FrozenList.of(
        line.removeprefix("m.py:") for line in outcome.lines[:-1]
    )


def test_clean_file() -> None:
    outcome = checked(
        (PurePosixPath("m.py"),), FrozenOrderedDict.of({"m.py": "x = (1, 2)\n"})
    )
    assert FrozenList.of(outcome.lines) == ("All checks passed",)
    assert outcome.status == 0


@pytest.mark.parametrize(
    ("source", "built"),
    FrozenList(
        ("x = {1, 2}\n", "a set literal"),
        ("x = {a for a in b}\n", "a set comprehension"),
        ("x = set(y)\n", "`set()`"),
        ("x = frozenset()\n", "`frozenset()`"),
    ),
)
def test_hash_ordered_sets(source: str, built: str) -> None:
    assert findings(source) == (f"1:5: IMM004 {built} {HASHED}",)


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "ok = x in {1, 2}\n",
        "ok = x not in {1, 2}\n",
        "ok = a < b in {1}\n",
        "x = obj.set()\n",
        "x = FrozenOrderedSet((1,))\n",
    ),
)
def test_membership_sets_and_other_calls(source: str) -> None:
    assert findings(source) == ()


def test_a_set_on_the_left_of_in_still_counts() -> None:
    assert findings("ok = {1} in x\n") == (
        f"1:6: IMM004 a set literal {HASHED}",
    )


def test_a_set_compared_by_equality_still_counts() -> None:
    assert findings("ok = x == {1}\n") == (
        f"1:11: IMM004 a set literal {HASHED}",
    )


@pytest.mark.parametrize(
    ("source", "name", "column"),
    FrozenList(
        ("def f(x: set[int]) -> None: ...\n", "set", 10),
        ("def f(x) -> frozenset[int]: ...\n", "frozenset", 13),
        ("x: AbstractSet[int] = y\n", "AbstractSet", 4),
        ("type X = typing.FrozenSet[int]\n", "FrozenSet", 10),
        ("def f[T: Collection[int]](x: T) -> T: ...\n", "Collection", 10),
        ("def f(x: 'Set[int]') -> None: ...\n", "Set", 10),
    ),
)
def test_unordered_annotations(source: str, name: str, column: int) -> None:
    assert f"1:{column}: IMM005 `{name}` {UNORDERED}" in findings(source)


@pytest.mark.parametrize(
    ("source", "spelled", "wanted", "column"),
    FrozenList(
        (
            "def f(x: tuple[int, ...]) -> None: ...\n",
            "tuple[T, ...]",
            SEQUENCE,
            10,
        ),
        (
            "def f(x) -> 'frozendict[str, int]': ...\n",
            "frozendict",
            MAPPING,
            13,
        ),
        (
            "x: types.MappingProxyType[str, int] = y\n",
            "MappingProxyType",
            MAPPING,
            4,
        ),
    ),
)
def test_unnamed_collections(
    source: str,
    spelled: str,
    wanted: str,
    column: int,
) -> None:
    assert findings(source) == (
        f"1:{column}: IMM006 `{spelled}` has a name in std.collections; fix: {wanted}",
    )


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "def f(x: tuple[int, str]) -> tuple[int]: ...\n",
        "def f(x: tuple[int, int, ...]) -> None: ...\n",
        "def f(x: tuple[...]) -> None: ...\n",
        "def f(x: Thing[int, ...]) -> None: ...\n",
        "def f(x: tuple[int, None]) -> None: ...\n",
        "class A:\n    __slots__: tuple[str, ...] = ()\n",
        "def f(x: 'not valid(') -> None: ...\n",
        "def f(x: Sequence[int], y: Mapping[str, int], z: Container[int]) -> None: ...\n",
        "def f[T](x: T) -> T: ...\n",
    ),
)
def test_allowed_annotations(source: str) -> None:
    assert findings(source) == ()


def test_findings_sort_by_position() -> None:
    source = "x = {1}\nclass A:\n    y: frozenset[int]\n"
    assert FrozenList.of(
        code
        for _, code, _ in (line.split(maxsplit=2) for line in findings(source))
    ) == ("IMM004", "IMM005")


def test_an_exception_covers_its_rule_in_matching_paths() -> None:
    source = "x = {1}\nclass A:\n    y: frozenset[int]\n"
    assert findings(source, entry("*.py", rule="IMM004")) == (
        f"3:8: IMM005 `frozenset` {UNORDERED}",
    )


@pytest.mark.parametrize(
    "exceptions",
    FrozenList(entry("other.py", rule="IMM004"), "", "[[exception]\n", None),
)
def test_findings_outside_any_exception_are_reported(
    exceptions: str | None,
) -> None:
    source = "x = {1}\nclass A:\n    y: frozenset[int]\n"
    assert len(findings(source, exceptions)) == 2


def test_summary_counts_every_file() -> None:
    texts = FrozenOrderedDict.of({"a.py": "x = {1}\n", "b.py": "y = set()\n"})
    outcome = checked((PurePosixPath("a.py"), PurePosixPath("b.py")), texts)
    assert FrozenList.of(outcome.lines) == (
        f"a.py:1:5: IMM004 a set literal {HASHED}",
        f"b.py:1:5: IMM004 `set()` {HASHED}",
        "Found 2 issues",
    )
    assert outcome.status == 1


def test_a_bad_string_annotation_does_not_hide_the_rest() -> None:
    assert findings(
        "def f(x: Mapping['bad(', frozenset[int]]) -> None: ...\n",
    ) == (f"1:26: IMM005 `frozenset` {UNORDERED}",)


def test_a_call_in_an_annotation_is_reported_once() -> None:
    assert findings(
        "def f(x: Annotated[int, MappingProxyType()]) -> None: ...\n",
    ) == (
        f"1:25: IMM006 `MappingProxyType` has a name in std.collections; fix: {MAPPING}",
    )


def test_syntax_errors_name_the_file() -> None:
    with pytest.raises(SyntaxError) as error:
        _ = checked(
            (PurePosixPath("bad.py"),),
            FrozenOrderedDict.of({"bad.py": "def (:\n"}),
        )
    assert error.value.filename == "bad.py"


def test_exception_globs_may_contain_colons() -> None:
    texts = FrozenOrderedDict.of({
        "c:x/m.py": "x = {1}\n",
        "exceptions.toml": entry("c:x/*.py", rule="IMM004"),
    })
    outcome = checked((PurePosixPath("c:x/m.py"),), texts)
    assert FrozenList.of(outcome.lines) == ("All checks passed",)


@pytest.mark.parametrize(
    ("source", "count"),
    FrozenList(
        ("return {'foo': 1}['foo']", 1),
        ("return (1, 2)[-1]", 1),
        ("return [1, 2][position]", 1),
        ("return Config[key][position]", 2),
        ("data[key] = 1", 1),
        ("del data[key]", 1),
        ("data[key] += 1", 1),
    ),
)
def test_runtime_element_access(source: str, count: int) -> None:
    code = f"def read(data, position, key, Config):\n    {source}\n"
    assert sum("IMM007" in line for line in findings(code)) == count


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "def read(items: Sequence[int]) -> Sequence[int]:\n    return items[1:]\n",
        "class Box[T]: ...\nvalue = Box[int | tuple[str, int]]()\n",
        "from concurrent.futures import Future\nIntFuture = Future[int]\n",
        "from concurrent.futures import Future\nfrom pathlib import Path\nfuture = Future[Path]()\n",
        "from concurrent.futures import Future as Task\nfrom pathlib import Path\nfuture = Task['Path']()\n",
        "from collections import deque\nfrom pathlib import Path\nseen = deque[Path]()\n",
        "class Box[T]: ...\nclass Specialized(Box[int]): ...\n",
        "from std.effect import Service\nfrom tools import Tools\nclass Processes(Service[Tools]): ...\n",
        "from typing import Sequence as Items\nalias = Items[int]\n",
        "class GenericValue[T]: ...\nvalue = GenericValue[int]()\n",
        "from enum import Enum\nclass Color(Enum):\n    RED = 1\nvalue = Color['RED']\n",
        "from re import search as find\nif match := find('a', text):\n    word = match[0]\n",
        "import re as regex\nfor match in regex.finditer('a', text):\n    word = match[0]\n",
    ),
)
def test_slice_type_parameter_and_regex_group_access(source: str) -> None:
    assert findings(source) == ()


@pytest.mark.parametrize(
    "call",
    FrozenList(
        "Queue[None]()",
        "Queue[datetime]()",
        "Queue[Result[int, str]]()",
        "Future[Result[T, E]]()",
        "Queue[Result[T, E]](maxsize=1)",
        "Queue[Event]()",
    ),
)
def test_imported_class_application_uses_only_the_base(call: str) -> None:
    source = (
        "from asyncio import Queue\n"
        "from concurrent.futures import Future\n"
        "from datetime import datetime\n"
        "from std.result import Result\n"
        "class Event: ...\n"
        "def construct[T, E]():\n"
        f"    return {call}\n"
    )
    assert findings(source) == ()


def test_project_bindings_decide_subscript_kind(tmp_path: Path) -> None:
    handlers = tmp_path / "handlers.py"
    _ = handlers.write_text(
        "class box[T]: ...\ncallbacks = {}\nHANDLERS = {}\nKEY = 'start'\n",
        encoding="utf-8",
    )
    outcome = run(
        FrozenOrderedDict.of({
            PurePosixPath("m.py"): (
                "from handlers import HANDLERS, KEY, box, callbacks\n"
                "value = box[None]()\n"
                "one = callbacks['start']()\n"
                "two = HANDLERS[KEY]()\n"
            ),
        }),
        exceptions=load(None),
        index=partial(indexed, root=tmp_path),
    )
    assert FrozenList.of(item.line for item in outcome.findings) == (3, 4)


@pytest.mark.parametrize(
    ("source", "where"),
    FrozenList(
        (
            "from typing import TypedDict\nclass Row(TypedDict):\n    value: str\ndef read(row: Row):\n    return row['value']\n",
            "5:12",
        ),
        (
            "from array import array\ndef read(items: array, key: int):\n    return items[key]\n",
            "3:12",
        ),
        (
            "from typing import Sequence\ndef read(items: Sequence[str]):\n    return items[-1]\n",
            "3:12",
        ),
        (
            "from typing import cast\ndef read(data, key):\n    return cast(str, data[key])\n",
            "3:22",
        ),
        (
            "from handlers import callbacks\ndef select():\n    return callbacks['start']()\n",
            "3:12",
        ),
        (
            "from typing import cast\nfrom config import aliases\ndef select(value):\n    return cast(aliases['number'], value)\n",
            "4:17",
        ),
        (
            "from handlers import HANDLERS, KEY\ndef select():\n    return HANDLERS[KEY]()\n",
            "3:12",
        ),
        ("def read(list, key):\n    return list[key]\n", "2:12"),
        ("import os\nhome = os.environ['HOME']\n", "2:8"),
        (
            "from missing import Queue\nvalue = Queue[int]()\n",
            "2:9",
        ),
        (
            (
                "from types import MappingProxyType\n"
                "from pathlib import Path\n"
                "HANDLERS = MappingProxyType({})\n"
                "value = HANDLERS[Path]()\n"
            ),
            "4:9",
        ),
        (
            "from typing import cast\ndef read(types, key, value):\n    return cast(types[key], value)\n",
            "3:17",
        ),
        (
            "def subclass(bases, key):\n    class Child(bases[key]): ...\n",
            "2:17",
        ),
        (
            "from std.effect import Service\ndef subclass(ports, key):\n    class Child(Service[ports[key]]): ...\n",
            "3:25",
        ),
    ),
)
def test_element_access_for_typed_and_shadowed_receivers(
    source: str,
    where: str,
) -> None:
    assert findings(source) == (
        f"{where}: IMM007 raw element access; fix: use a named field, mapping lookup, iteration, or unpacking",
    )


def test_a_container_looks_up_its_own_field_in_getitem() -> None:
    source = "class Box:\n    def __getitem__(self, key):\n        return self._items[key]\n"
    assert findings(source) == ()


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "class Box:\n    def __getitem__(self, key):\n        return other._items[key]\n",
        "class Box:\n    def __getitem__(self, key):\n        return key[0]\n",
        "class Box:\n    def __getitem__(self, key):\n        return self.x.y[key]\n",
        "class Box:\n    def lookup(self, key):\n        return self._items[key]\n",
        "def __getitem__(self, key):\n    return self._items[key]\n",
    ),
)
def test_other_subscripts_near_getitem_are_raw_element_access(
    source: str,
) -> None:
    assert sum("IMM007" in line for line in findings(source)) == 1


def test_completed_immutability_reports_stale_exceptions() -> None:
    found = findings("value = ()\n", entry("*.py", rule="IMM004"))
    assert any("exceptions.toml (*.py, IMM004)" in line for line in found)


@pytest.mark.parametrize(
    ("use", "count"),
    FrozenList(
        (
            "def run(port: Capability[Account, Account]): return port[resource](work)",
            0,
        ),
        (
            "def resolve() -> Capability[Account, Account]: ...\nresult = resolve()[value](work)",
            0,
        ),
        ("result = account.provides(value)(work)", 0),
        (
            "wrapper = account.managed(opened, closed)\nresult = wrapper(key)(work)",
            0,
        ),
        ("result = account[value >> acquire](work)", 0),
        ("bound = account[value]\nresult = bound(work)", 0),
        ("result = account[value](work)[0]", 1),
        ("def run(account): return account[key](work)", 1),
        ("result = mapping[key](work)", 1),
        ("def run(port: Bound[Account]): return port[work]", 1),
        ("result = account.provides(value)[work]", 1),
        ("result = account[rows[0]](work[0])", 2),
        ("result = retry[schedule](work)", 0),
        ("result = retry(on=OSError)[schedule](work)", 0),
        (
            "policy = retry(on=OSError)\nselected = policy[schedule]\nresult = selected(work)",
            0,
        ),
        ("result = locked[shared(wait=False)](work)", 0),
        ("result = published[writer](work)", 0),
        ("result = retry[policies[0]](rows[0])", 2),
        ("import std.files as files\nresult = files.locked[acquire](work)", 0),
        (
            "from std.files import published as publish\nhandler = publish[writer]",
            0,
        ),
        (
            "import std.capabilities\nresult = std.capabilities.retry[schedule](work)",
            0,
        ),
        (
            "from std.capabilities import retry as again\npolicy = again(on=Bad)\nresult = policy[delay](work)",
            0,
        ),
        ("from other import locked\nresult = locked[acquire](work)", 1),
        (
            "import std.files as fs\ndef run(fs): return fs.locked[acquire](work)",
            1,
        ),
        (
            "import std.capabilities as caps\ncaps = foreign\nresult = caps.retry[schedule](work)",
            1,
        ),
        (
            "import std.files as fs\nfs = other\nresult = fs.published[writer](work)",
            1,
        ),
        ("def run(retry): return retry[delay](work)", 1),
        ("retry = mapping\nresult = retry[delay](work)", 1),
        (
            "policy = retry(on=Bad)\npolicy = other\nresult = policy[delay](work)",
            1,
        ),
        ("result = rows[0]", 1),
    ),
)
def test_provider_application_keeps_ordinary_subscripts_visible(
    use: str,
    count: int,
) -> None:
    source = (
        "from std.capabilities import Capability, Provider as Bound, capability as offered, retry\n"
        "from std.files import locked, published, shared\n"
        "account = offered(Account)\n"
        f"{use}\n"
    )
    assert sum("IMM007" in line for line in findings(source)) == count


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "item, = items",
        "(item,) = items",
        "((key, value),) = pairs",
        "first, (second,) = pair",
        "for item, in rows: pass",
        "values = tuple(item for (item,) in rows)",
        "with opened() as (item,): pass",
    ),
)
def test_single_item_tuple_target_is_reported(source: str) -> None:
    [finding] = findings(source)
    assert finding.endswith(
        "IMM008 single-item tuple target; fix: use square brackets to unpack exactly one item, as in [item] = items"
    )


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "[item] = items",
        "[(key, value)] = pairs",
        "first, second = pair",
        "(*items,) = values",
        "value = (item,)",
        "(item) = value",
        "del (item,)",
        "match value:\n    case (item,): pass",
    ),
)
def test_other_tuple_uses_and_bracket_targets_are_allowed(source: str) -> None:
    assert findings(source) == ()
