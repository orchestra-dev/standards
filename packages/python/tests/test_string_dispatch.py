from ast import parse
from pathlib import Path, PurePath, PurePosixPath
from textwrap import indent
from typing import Final

import pytest
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from standards_python.rules.catalog import MATCH_STRING_DISPATCH
from standards_python.rules.string_dispatch import EnumKeys, findings
from standards_python.rules.symbol_rules import run
from tests.symbols import in_memory

REPORTED: Final = FrozenList((MATCH_STRING_DISPATCH,))
CLEAR: Final = FrozenList[str]()


@pytest.mark.parametrize(
    ("cases", "expected"),
    FrozenList((
        ('case "a": return alpha(x)\ncase "b": return beta(x)', REPORTED),
        (
            (
                'case "a": alpha(value=x)\ncase "b": beta(value=x)\n'
                "case _: missed.append(x)"
            ),
            REPORTED,
        ),
        (
            (
                'case "a": return alpha(x)\ncase "b": return beta(x)\n'
                "case _: raise KeyError(op)"
            ),
            REPORTED,
        ),
        ('case "a": return x + 1\ncase "b": return x - 1', CLEAR),
        ('case "a": emit(x); alpha(x)\ncase "b": beta(x)', CLEAR),
        ('case "a" if x: alpha(x)\ncase "b": beta(x)', CLEAR),
        ('case "a": alpha(x)\ncase "b": beta(x)\ncase _ if x: fail(x)', CLEAR),
        ('case "a": alpha(x)\ncase "b": beta(y)', CLEAR),
        ('case "a": alpha(x)\ncase "b": beta(y=x)', CLEAR),
        ('case "a": alpha(value=x)\ncase "b": beta(other=x)', CLEAR),
        ('case "a": alpha(work())\ncase "b": beta(work())', CLEAR),
        ('case "a": alpha(x)\ncase "b": return beta(x)', CLEAR),
        ('case "a": alpha(x)\ncase "b": alpha(x)', CLEAR),
        ('case "a": alpha(x)\ncase "a": beta(x)', CLEAR),
        ('case "a": alpha(x)\ncase 1: beta(x)', CLEAR),
        ('case "a" | "b": alpha(x)\ncase "c": beta(x)', CLEAR),
        (
            'case "a": alpha(x)\ncase "b": beta(x)\ncase other: fail(other)',
            CLEAR,
        ),
        ('case "a": alpha(x)\ncase _: beta(x)', CLEAR),
    )),
)
def test_match_string_dispatch_requires_uniform_call_arms(
    cases: str,
    *,
    expected: OrderedSequence[str],
) -> None:
    tree = parse(
        f"def route(op, x, y):\n    match op:\n{indent(cases, ' ' * 8)}"
    )
    kinds = symbol_kinds(tree, file=Path("app.py"), root=Path())
    found = FrozenList(
        item.scope
        for item in findings(tree, kinds=kinds, enum_keys=empty_enum_keys)
    )
    assert found == expected


def empty_enum_keys(_file: PurePath) -> EnumKeys:
    return FrozenOrderedDict()


@pytest.mark.parametrize(
    ("base", "declarations", "pattern", "expected"),
    FrozenList((
        ("StrEnum", "A = auto()\nB = auto()", "Op.B", REPORTED),
        ("StrEnum", 'A = "a"\nB = "b"', "Op.B", REPORTED),
        ("StrEnum", 'A = "a"\nB = "a"', "Op.B", CLEAR),
        ("StrEnum", 'A = "a"\nB = "b"', "Op.ABSENT", CLEAR),
        ("StrEnum", '_ignore_ = "B"\nA = "a"\nB = "b"', "Op.B", CLEAR),
        ("Enum", 'A = "a"\nB = "b"', "Op.B", CLEAR),
    )),
)
def test_match_string_dispatch_resolves_imported_enum_members(
    tmp_path: Path,
    base: str,
    declarations: str,
    pattern: str,
    *,
    expected: OrderedSequence[str],
) -> None:
    module = (
        f"from enum import {base} as Base, auto\n"
        f"class Operation(Base):\n{indent(declarations, ' ' * 4)}\n"
    )
    _ = (tmp_path / "operations.py").write_text(module)
    text = (
        "from operations import Operation as Op\n"
        "def route(op, value):\n"
        "    match op:\n"
        "        case Op.A: return alpha(value)\n"
        f"        case {pattern}: return beta(value)\n"
    )
    found = (
        run(
            tmp_path,
            sources=FrozenOrderedDict.of({
                PurePosixPath("operations.py"): module,
                PurePosixPath("app.py"): text,
            }),
            exceptions=load(None),
            selection=in_memory(tmp_path),
        )
        .outcome()
        .findings
    )
    assert FrozenList(finding.rule for finding in found) == expected


def test_match_string_dispatch_rejects_known_nonfunction_bindings() -> None:
    text = (
        "alpha = 1\n"
        "beta = 2\n"
        "match op:\n"
        '    case "a": alpha(x)\n'
        '    case "b": beta(x)\n'
    )
    tree = parse(text)
    kinds = symbol_kinds(tree, file=Path("app.py"), root=Path())
    assert (
        FrozenList(findings(tree, kinds=kinds, enum_keys=empty_enum_keys)) == ()
    )
