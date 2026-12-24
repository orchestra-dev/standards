from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available
from standards_python.rules import std_api, symbol_rules
from tests.symbols import in_memory

FILE: Final = PurePosixPath("src/app/settings.py")
RULE: Final = "toml-scalar-order"
SCHEMA: Final = """\
from datetime import date, datetime, time
from std.collections import FrozenList, FrozenOrderedDict
type Scalar = bool | int | float | str | datetime | date | time
type Frozen[T] = T | FrozenList[Frozen[T]] | FrozenOrderedDict[str, Frozen[T]]
"""
SOURCE: Final = """\
from typing import TypedDict, Annotated as Ordered
from datetime import date, datetime, time
from pydantic import Field as option
from std.codec import Toml as document
from settings import Scalar as Item, Frozen
type Value = Frozen[Ordered[Item, option(union_mode="left_to_right")]]
Entries = TypedDict("Entries", {}, extra_items=Value)
def parse(data):
    return document(Entries).parse(data)
"""
MODEL: Final = """\
def _temporal_union(node, *, choices): ...
def _prefer_text(value, handler, *, text): ...
"""


def findings(
    root: Path,
    source: str = SOURCE,
    *,
    modules: tuple[str, str] = (SCHEMA, MODEL),
    path: PurePosixPath = FILE,
    exceptions: str = "",
) -> Iterator[int]:
    schema, model = modules
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/collections.py": "class FrozenList: ...\nclass FrozenOrderedDict: ...\n",
            "std/codec/__init__.py": "class Toml: ...\n",
            "std/codec/_model.py": model,
            "pydantic/__init__.py": "from pydantic.fields import Field as Field\n",
            "pydantic/fields.py": "def Field(**options): ...\n",
            "settings.py": schema,
        }),
    )
    provided = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    verdict = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({path: source}),
        exceptions=load(exceptions),
        selection=in_memory(root),
        policy=symbol_rules.Policy(provided=provided),
    ).outcome()
    return (item.line or 0 for item in verdict.findings if item.rule == RULE)


@pytest.mark.parametrize(
    "source",
    FrozenList((
        SOURCE,
        SOURCE.replace("Entries).parse", "Value).parse"),
        SOURCE.replace("Frozen[Ordered", "Ordered").replace('")]]', '")]'),
        SOURCE.replace(
            "Ordered[Item,",
            "Ordered[bool | int | float | str | date | time | datetime,",
        ),
        SOURCE.replace("Entries).parse", "dict[str, Value]).parse"),
        SOURCE.replace(
            "def parse",
            "Other = TypedDict('Other', {}, extra_items=Value)\nreader = document(Other)\ndef parse",
        ),
    )),
)
def test_reports_a_generic_ordered_toml_scalar_once(
    tmp_path: Path,
    source: str,
) -> None:
    assert FrozenList(findings(tmp_path, source)) == FrozenList((6,))


@pytest.mark.parametrize(
    ("old", "new"),
    FrozenList((
        ("Ordered[Item,", "Ordered[date | str,"),
        (
            "Ordered[Item,",
            "Ordered[bool | int | float | date | str | time | datetime,",
        ),
        (
            "Ordered[Item,",
            "Ordered[bool | int | float | str | date | time | datetime | bytes,",
        ),
        (
            "Ordered[Item,",
            "Ordered[bool | int | float | Ordered[str, option(min_length=1)] | date | time | datetime,",
        ),
        ("Ordered[Item,", "Ordered[Missing,"),
        ("Ordered[Item,", "Ordered[date,"),
        ("option(union_mode", "validator(union_mode"),
        ("option(union_mode", "option(strict=True, union_mode"),
        ("left_to_right", "smart"),
        ('")]]', '"), custom]]'),
        ("Frozen[Ordered", "Unknown[Ordered"),
        ("document(Entries)", "Other(Entries)"),
        ("document(Entries)", "document(Unknown)"),
        ("parse(data):", "parse(data, document):"),
        ("TypedDict(", "configuration("),
        ("extra_items=Value", "extra_items=Other"),
        ("extra_items=Value", "extra_items=Ordered[Value, custom]"),
        ("from settings import", "from absent import"),
    )),
)
def test_leaves_domain_and_unresolved_schemas_alone(
    tmp_path: Path,
    old: str,
    new: str,
) -> None:
    modified = SOURCE.replace(old, new)
    assert not FrozenList(findings(tmp_path, modified))


def test_proves_union_and_project_support(tmp_path: Path) -> None:
    partial = MODEL.replace("_prefer_text", "another")
    assert not FrozenList(findings(tmp_path, modules=(SCHEMA, partial)))
    reordered = SCHEMA.replace("str | datetime", "datetime | str")
    assert not FrozenList(findings(tmp_path, modules=(reordered, MODEL)))
    custom = SCHEMA.replace("T | FrozenList", "int | FrozenList")
    assert not FrozenList(findings(tmp_path, modules=(custom, MODEL)))
    path = PurePosixPath("tests/test_reader.py")
    assert not FrozenList(findings(tmp_path, path=path))


def test_allows_a_named_alias_to_keep_its_order(tmp_path: Path) -> None:
    note = entry(str(FILE), rule=RULE) + 'names = ["Value"]\n'
    assert not FrozenList(findings(tmp_path, exceptions=note))
