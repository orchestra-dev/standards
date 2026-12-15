from ast import parse
from pathlib import Path

import pytest
from checks.base.catalog import supported_kind
from librarian.shell.python_symbols import symbol_kinds
from std.collections import FrozenList

from standards_python.rules.catalog import (
    DISPATCH_ON_A_KIND_FIELD,
    PYTHON_RULES,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
)
from standards_python.rules.enum_rules import findings


@pytest.mark.parametrize(
    ("statement", "matches"),
    FrozenList((
        ("row.type is choice.ready", 1),
        ("row.kind is not choice.ready", 1),
        ("row.kind == choice.ready == choice.other", 1),
        ("row.event_kind != choices.choice.ready", 1),
        ("row.kind == choice.missing", 0),
        ("row.kind == ChoiceKind.READY", 0),
        ("row.kind in options", 1),
        ("row.kind not in [choice.ready]", 1),
        ("row.kind in (ChoiceKind.READY,)", 0),
        ("row.kind in invalid", 0),
        ("choice is choice.ready", 0),
        ("match row.kind:\n    case choice.ready: pass", 1),
        ("match row.kind:\n    case ChoiceKind.READY: pass", 0),
        ("match choice:\n    case choice.ready: pass", 0),
        ("def check(choice):\n    return row.kind == choice.ready", 0),
        ("def check(options):\n    return row.kind in options", 0),
    )),
)
def test_dispatch_recognizes_actual_enum_members(
    tmp_path: Path,
    statement: str,
    *,
    matches: int,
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
    assert found == (DISPATCH_ON_A_KIND_FIELD,) * matches


@pytest.mark.parametrize(
    ("header", "fields", "matches"),
    FrozenList((
        ("@record\nclass Row:", "other: choice\n    detail: str | None", 1),
        ("@dataclass(frozen=True)\nclass Row:", "kind: choice", 0),
        (
            "@record\nclass Row:",
            "tag: ChoiceKind\n    detail: str | None",
            0,
        ),
        ("class Row:", "kind: choice\n    detail: str | None", 0),
        (
            "@record\nclass Row:",
            "kind: Literal[1, 2]\n    note: str | None",
            0,
        ),
        (
            "class str: pass\n@record\nclass Row:",
            "kind: str\n    x: int | None\n    y: int | None",
            0,
        ),
        (
            "class Row(TypedDict):",
            "state: Choices[1, 2]\n    note: None | str",
            1,
        ),
        (
            "class Row(BaseModel):",
            "state: typing.Literal[1]\n    note: str | None",
            0,
        ),
        (
            "@closed_record\n@record\nclass Row:",
            "tag: choice\n    detail: str | None",
            0,
        ),
        ("@record\nclass Row:", "tag: str\n    a: str | None", 0),
        (
            "@record\nclass Row:",
            "tag: str\n    a: str | None\n    b: None | int",
            1,
        ),
    )),
)
def test_only_records_with_a_discriminator_and_nullable_fields_are_found(
    tmp_path: Path,
    header: str,
    fields: str,
    *,
    matches: int,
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
    assert found == (RECORD_TAGGED_UNION_DISCRIMINATOR,) * matches


@pytest.mark.parametrize(
    "rule",
    FrozenList((DISPATCH_ON_A_KIND_FIELD, RECORD_TAGGED_UNION_DISCRIMINATOR)),
)
def test_the_enum_rule_ids_accept_exceptions(rule: str) -> None:
    assert supported_kind(PYTHON_RULES, rule=rule, defined=()) == "rules"
