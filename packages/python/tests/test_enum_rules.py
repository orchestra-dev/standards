from ast import parse
from pathlib import Path
lazy from collections.abc import Sequence

import pytest
from checks.base.catalog import supported_kind
from librarian.shell.python_symbols import symbol_kinds
from std.collections import FrozenList

from standards_python.rules.catalog import (
    DISPATCH_ON_A_KIND_FIELD,
    MODULE_OBJECT_SENTINEL,
    PYTHON_RULES,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
)
from standards_python.rules.enum_rules import findings


@pytest.mark.parametrize(
    ("statement", "matched"),
    FrozenList((
        ("row.type is choice.ready", True),
        ("row.kind is not choice.ready", True),
        ("row.kind == choice.ready == choice.other", True),
        ("row.event_kind != choices.choice.ready", True),
        ("row.kind == choice.missing", False),
        ("row.kind == ChoiceKind.READY", False),
        ("row.kind in options", True),
        ("row.kind not in [choice.ready]", True),
        ("row.kind in (ChoiceKind.READY,)", False),
        ("row.kind in invalid", False),
        ("choice is choice.ready", False),
        ("match row.kind:\n    case choice.ready: pass", True),
        ("match row.kind:\n    case ChoiceKind.READY: pass", False),
        ("match choice:\n    case choice.ready: pass", False),
        ("def check(choice):\n    return row.kind == choice.ready", False),
        ("def check(options):\n    return row.kind in options", False),
    )),
)
def test_dispatch_recognizes_actual_enum_members(
    tmp_path: Path,
    statement: str,
    *,
    matched: bool,
) -> None:
    _ = (tmp_path / "choices.py").write_text(
        "from enum import Enum as Base\nclass choice(Base):\n    ready = 1\n"
    )
    _ = (tmp_path / "reexport.py").write_text(
        "from choices import choice as chosen\n"
    )
    text = (
        "import choices\n"
        "from reexport import chosen as choice\n"
        "class ChoiceKind:\n"
        "    READY = 1\n"
        "options = FrozenOrderedSet((choice.ready,))\n"
        "invalid = [ChoiceKind.READY]\n"
        f"{statement}\n"
    )
    file = tmp_path / "app.py"
    _ = file.write_text(text)
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList(
        finding.scope for finding in findings(tree, kinds=kinds, path=file)
    )
    assert found == ((DISPATCH_ON_A_KIND_FIELD,) if matched else ())


@pytest.mark.parametrize(
    ("header", "fields", "matched"),
    FrozenList((
        ("@record\nclass Row:", "other: choice\n    detail: str | None", True),
        ("@dataclass(frozen=True)\nclass Row:", "kind: choice", False),
        (
            "@record\nclass Row:",
            "tag: ChoiceKind\n    detail: str | None",
            False,
        ),
        ("class Row:", "kind: choice\n    detail: str | None", False),
        (
            "@record\nclass Row:",
            "kind: Literal[1, 2]\n    note: str | None",
            False,
        ),
        (
            "class str: pass\n@record\nclass Row:",
            "kind: str\n    x: int | None\n    y: int | None",
            False,
        ),
        (
            "class Row(TypedDict):",
            "state: Choices[1, 2]\n    note: None | str",
            True,
        ),
        (
            "class Row(BaseModel):",
            "state: typing.Literal[1]\n    note: str | None",
            False,
        ),
        (
            "@closed_record\n@record\nclass Row:",
            "tag: choice\n    detail: str | None",
            False,
        ),
        ("@record\nclass Row:", "tag: str\n    a: str | None", False),
        (
            "@record\nclass Row:",
            "tag: str\n    a: str | None\n    b: None | int",
            True,
        ),
    )),
)
def test_only_records_with_a_discriminator_and_nullable_fields_are_found(
    tmp_path: Path,
    header: str,
    fields: str,
    *,
    matched: bool,
) -> None:
    _ = (tmp_path / "choices.py").write_text(
        "from enum import IntEnum\nclass choice(IntEnum):\n    ready = 1\n"
    )
    text = (
        "from choices import choice\n"
        "import typing\n"
        "from typing import Literal as Choices\n"
        "class Literal: pass\n"
        "class ChoiceKind: pass\n"
        f"{header}\n    {fields}\n"
    )
    file = tmp_path / "app.py"
    _ = file.write_text(text)
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList(
        finding.scope for finding in findings(tree, kinds=kinds, path=file)
    )
    assert found == ((RECORD_TAGGED_UNION_DISCRIMINATOR,) if matched else ())


@pytest.mark.parametrize(
    "rule",
    FrozenList((
        DISPATCH_ON_A_KIND_FIELD,
        MODULE_OBJECT_SENTINEL,
        RECORD_TAGGED_UNION_DISCRIMINATOR,
    )),
)
def test_the_enum_rule_ids_accept_exceptions(rule: str) -> None:
    assert supported_kind(PYTHON_RULES, rule=rule, defined=()) == "rules"


@pytest.mark.parametrize(
    ("text", "locations"),
    FrozenList((
        ("MISSING = object()\nOTHER: Final = object()", ((1, 0), (2, 0))),
        ("MISSING = OTHER = object()", ((1, 0),)),
        (
            (
                "if condition:\n    if nested:\n        FIRST = object()\n"
                "else:\n    SECOND: Final = object()"
            ),
            ((3, 8), (5, 4)),
        ),
        ("import builtins\nMISSING = builtins.object()", ((2, 0),)),
        ("import builtins as bi\nMISSING = bi.object()", ((2, 0),)),
        ("from builtins import object as make\nMISSING = make()", ((2, 0),)),
        ("def object(): pass\nMISSING = object()", ()),
        ("from elsewhere import object\nMISSING = object()", ()),
        ("import builtins as bi\nbi = other\nMISSING = bi.object()", ()),
        ("MISSING = object(arg)\nOTHER = object(key=arg)", ()),
        ("def local():\n    missing = object()", ()),
        ("async def local():\n    missing = object()", ()),
        ("class Local:\n    missing = object()", ()),
        ("MISSING = Missing.TOKEN\nEMPTY = Empty()\nMISSING: Final", ()),
        ("MISSING = list()\nOTHER = (lambda: None)()", ()),
    )),
)
def test_module_object_sentinels(
    tmp_path: Path, text: str, locations: Sequence[tuple[int, int]]
) -> None:
    file = tmp_path / "app.py"
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList(findings(tree, kinds=kinds, path=file))

    assert FrozenList((item.line, item.column) for item in found) == locations
    for item in found:
        assert item.scope == MODULE_OBJECT_SENTINEL
        assert "one-member enum" in item.message
        assert "`is`" in item.message
        assert "frozen record" in item.message
        assert "`==`" in item.message
