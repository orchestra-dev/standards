from ast import parse
from pathlib import Path

import pytest
from checks.base.catalog import supported_kind
from librarian.shell.python_symbols import symbol_kinds
from std.collections import FrozenList, OrderedSequence

from standards_python.rules.catalog import MODULE_OBJECT_SENTINEL, PYTHON_RULES
from standards_python.rules.module_sentinels import findings


def test_module_object_sentinel_rule_accepts_exceptions() -> None:
    assert (
        supported_kind(PYTHON_RULES, rule=MODULE_OBJECT_SENTINEL, defined=())
        == "rules"
    )


@pytest.mark.parametrize(
    ("text", "locations"),
    FrozenList(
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
        ('MISSING: Final = sentinel("MISSING")', ()),
        ("MISSING = Missing.TOKEN\nEMPTY = Empty()\nMISSING: Final", ()),
        ("MISSING = list()\nOTHER = (lambda: None)()", ()),
    ),
)
def test_module_object_sentinels(
    tmp_path: Path,
    text: str,
    locations: OrderedSequence[tuple[int, int]],
) -> None:
    file = tmp_path / "app.py"
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList.of(findings(tree, kinds=kinds))

    assert (
        FrozenList.of((item.line, item.column) for item in found) == locations
    )
    for item in found:
        assert item.scope == MODULE_OBJECT_SENTINEL
        assert 'MISSING: Final = sentinel("MISSING")' in item.message
        assert "`is`" in item.message
