from ast import parse
from functools import partial
from pathlib import Path, PurePath
from textwrap import indent

import pytest
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import indexed
from standards_python.rules.catalog import MATCH_STRING_DISPATCH
from standards_python.rules.string_dispatch import Member, findings
from standards_python.rules.symbol_rules import run


@pytest.mark.parametrize(
    ("cases", "matched"),
    FrozenList((
        ('case "a": return alpha(x)\ncase "b": return beta(x)', True),
        (
            (
                'case "a": alpha(value=x)\ncase "b": beta(value=x)\n'
                "case _: missed.append(x)"
            ),
            True,
        ),
        (
            (
                'case "a": return alpha(x)\ncase "b": return beta(x)\n'
                "case _: raise KeyError(op)"
            ),
            True,
        ),
        ('case "a": return x + 1\ncase "b": return x - 1', False),
        ('case "a": emit(x); alpha(x)\ncase "b": beta(x)', False),
        ('case "a" if x: alpha(x)\ncase "b": beta(x)', False),
        ('case "a": alpha(x)\ncase "b": beta(x)\ncase _ if x: fail(x)', False),
        ('case "a": alpha(x)\ncase "b": beta(y)', False),
        ('case "a": alpha(x)\ncase "b": beta(y=x)', False),
        ('case "a": alpha(value=x)\ncase "b": beta(other=x)', False),
        ('case "a": alpha(work())\ncase "b": beta(work())', False),
        ('case "a": alpha(x)\ncase "b": return beta(x)', False),
        ('case "a": alpha(x)\ncase "b": alpha(x)', False),
        ('case "a": alpha(x)\ncase "a": beta(x)', False),
        ('case "a": alpha(x)\ncase 1: beta(x)', False),
        ('case "a" | "b": alpha(x)\ncase "c": beta(x)', False),
        (
            'case "a": alpha(x)\ncase "b": beta(x)\ncase other: fail(other)',
            False,
        ),
        ('case "a": alpha(x)\ncase _: beta(x)', False),
    )),
)
def test_match_string_dispatch_requires_uniform_call_arms(
    cases: str, *, matched: bool
) -> None:
    tree = parse(
        f"def route(op, x, y):\n    match op:\n{indent(cases, ' ' * 8)}"
    )
    kinds = symbol_kinds(tree, file=Path("app.py"), root=Path())
    found = FrozenList(
        item.scope
        for item in findings(tree, kinds=kinds, enum_keys=empty_enum_keys)
    )
    assert found == ((MATCH_STRING_DISPATCH,) if matched else ())


def empty_enum_keys(
    _file: PurePath,
) -> FrozenOrderedDict[Member, str]:
    return FrozenOrderedDict()


@pytest.mark.parametrize(
    ("base", "declarations", "pattern", "matched"),
    FrozenList((
        ("StrEnum", "A = auto()\nB = auto()", "Op.B", True),
        ("StrEnum", 'A = "a"\nB = "b"', "Op.B", True),
        ("StrEnum", 'A = "a"\nB = "a"', "Op.B", False),
        ("StrEnum", 'A = "a"\nB = "b"', "Op.ABSENT", False),
        ("StrEnum", '_ignore_ = "B"\nA = "a"\nB = "b"', "Op.B", False),
        ("Enum", 'A = "a"\nB = "b"', "Op.B", False),
    )),
)
def test_match_string_dispatch_resolves_imported_enum_members(
    tmp_path: Path, base: str, declarations: str, pattern: str, *, matched: bool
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
    found = run(
        tmp_path,
        sources=FrozenOrderedDict.of({"operations.py": module, "app.py": text}),
        exceptions=load(None),
        index=partial(indexed, root=tmp_path),
    ).findings
    assert FrozenList(finding.rule for finding in found) == (
        (MATCH_STRING_DISPATCH,) if matched else ()
    )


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
