from ast import parse
from json import dumps
from pathlib import Path, PurePosixPath

import pytest
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
lazy from checks.base.exceptions import RuleId

from standards_python.languages.ruff_policy import (
    ApiPolicy,
    Probe,
    policy_findings,
)
from standards_python.languages.tool_reports import (
    Location,
    RuffFinding,
    ruff_violations,
)
from standards_python.rules import ruff_booleans
from standards_python.rules.bool_rules import RecordForm, findings
from standards_python.rules.catalog import BOOL_FIELD, BOOL_PARAMETER


@pytest.mark.parametrize(
    ("text", "locations"),
    FrozenList((
        (
            (
                "from std.record import record\n"
                "@record\nclass Reads:\n    tests_that_reach: bool\n"
            ),
            ((BOOL_FIELD, (4, 4)),),
        ),
        (
            (
                "from dataclasses import dataclass as frozen\n"
                "import builtins as bi\n"
                "@frozen(frozen=True)\nclass Options:\n    strict: bi.bool | None\n"
            ),
            ((BOOL_FIELD, (5, 4)),),
        ),
        (
            (
                "from typing import NamedTuple, Optional, TypedDict\n"
                "class Settings(TypedDict):\n    strict: Optional[bool]\n"
                "class Entry(NamedTuple):\n    enabled: 'bool | None'\n"
            ),
            ((BOOL_FIELD, (3, 4)), (BOOL_FIELD, (5, 4))),
        ),
        (
            (
                "from typing import TypedDict\n"
                "Settings = TypedDict('Settings', {'active': bool})\n"
            ),
            ((BOOL_FIELD, (2, 34)),),
        ),
        (
            (
                "from pydantic import BaseModel\n"
                "class Settings(BaseModel):\n    strict: bool\n"
                "class BuildSettings(Settings):\n    enabled: bool\n"
            ),
            ((BOOL_FIELD, (3, 4)), (BOOL_FIELD, (5, 4))),
        ),
        (
            (
                "async def read(first: bool, /, second: bool, *args: bool, "
                "strict: 'bool' = False, **kwargs: bool) -> bool: ...\n"
            ),
            FrozenList(
                (BOOL_PARAMETER, (1, col)) for col in (15, 31, 46, 58, 84)
            ),
        ),
        (
            (
                "from typing import TypeGuard, TypeIs\n"
                "from std.result import Result\n"
                "def has_path(path: str) -> bool: ...\n"
                "def is_path(value: object) -> TypeIs[str]: ...\n"
                "def guard_path(value: object) -> TypeGuard[str]: ...\n"
                "def result_data(payload: Result[bool, str]) -> bool: ...\n"
            ),
            (),
        ),
        (
            (
                "from dataclasses import dataclass\n"
                "@dataclass\nclass Values:\n    mode: ReadMode\n    bits: tuple[bool, ...]\n"
            ),
            (),
        ),
        (
            (
                "class bool: ...\n"
                "def read(*, mode: bool) -> bool: ...\n"
                "class TypedDict: ...\n"
                "class Local(TypedDict):\n    mode: bool\n"
            ),
            (),
        ),
        (
            (
                "from std.result import Ok as Started\n"
                "def step(held: bool):\n    return Started(held)\n"
                "Started(True) >> step\n"
            ),
            (),
        ),
        (
            (
                "from std.effect import settled\nfrom std.result import Ok\n"
                "def step(held: bool):\n    return settled(Ok(held))\n"
                "settled(Ok(True)) >> step\n"
            ),
            (),
        ),
        (
            (
                "from std.result import Ok, Result\n"
                "def step(held: bool):\n    return Ok(held)\n"
                "def chain(result: Result[bool, str]):\n    return result >> step\n"
            ),
            (),
        ),
        (
            (
                "from std.result import Ok\n"
                "def step(held: bool):\n    return Ok(held)\n"
                "started = Ok(True)\n"
                "started >> step\n"
            ),
            (),
        ),
        (
            (
                "from std.result import Ok, failing\n"
                "@failing\ndef probe() -> bool:\n    return True\n"
                "def step(held: bool):\n    return Ok(held)\n"
                "probe() >> step\n"
            ),
            (),
        ),
        (
            (
                "from std.result import Ok\n"
                "def step(held: bool):\n    return Ok(held)\n"
                "Ok(True) >> step\n"
                "step(held=False)\n"
            ),
            ((BOOL_PARAMETER, (2, 9)),),
        ),
        (
            "def step(held: bool): ...\n42 >> step\n",
            ((BOOL_PARAMETER, (1, 9)),),
        ),
        (
            (
                "from std.result import Ok\n"
                "def step(held: bool, *, strict: bool = False):\n    return Ok(held)\n"
                "Ok(True) >> step\n"
            ),
            ((BOOL_PARAMETER, (2, 24)),),
        ),
    )),
)
def test_bool_fields_and_parameters(
    tmp_path: Path,
    text: str,
    locations: OrderedSequence[tuple[RuleId, tuple[int, int]]],
) -> None:
    file = tmp_path / "app.py"
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList(findings(tree, kinds=kinds, file=file))

    assert (
        FrozenList(
            sorted((item.scope, (item.line, item.column)) for item in found)
        )
        == locations
    )
    for item in found:
        assert "enum" in item.message
        assert "union of records" in item.message


def test_shell_typed_dicts_keep_external_boolean_fields(tmp_path: Path) -> None:
    text = (
        "from dataclasses import dataclass\n"
        "from typing import TypedDict\n"
        "class Wire(TypedDict):\n    enabled: bool\n"
        "Payload = TypedDict('Payload', {'enabled': bool})\n"
        "@dataclass\nclass Options:\n    enabled: bool\n"
        "def decode(*, strict: bool): ...\n"
    )
    tree = parse(text)
    file = tmp_path / "shell.py"
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList(
        findings(
            tree,
            kinds=kinds,
            file=file,
            excluded=FrozenOrderedSet((RecordForm.TYPED_DICT,)),
        )
    )

    assert FrozenList((item.scope, item.line) for item in found) == (
        (BOOL_FIELD, 8),
        (BOOL_PARAMETER, 9),
    )


def test_ruff_exempts_only_std_boolean_payload_sites(tmp_path: Path) -> None:
    text = (
        "from std.result import Ok as Start\n"
        "from elsewhere import Ok\n"
        "def step(held: bool, strict: bool):\n    return Start(held)\n"
        "Start(True) >> step\n"
        "Ok(True); ordinary(True); Start(False)\n"
    )
    tree = parse(text)
    file = tmp_path / "shell.py"
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    assert FrozenList(ruff_booleans.allowed(tree, kinds=kinds, file=file)) == (
        ruff_booleans.Site(code="FBT001", position=(3, 9)),
        ruff_booleans.Site(code="FBT003", position=(6, 32)),
        ruff_booleans.Site(code="FBT003", position=(5, 6)),
    )


def positional_value_at(
    file: Path,
    *,
    code: str,
    row: int,
    column: int,
) -> RuffFinding:
    return RuffFinding(
        code=code,
        name=None,
        message="boolean positional argument",
        filename=str(file),
        location=Location(row=row, column=column),
    )


@pytest.mark.parametrize("probe", FrozenList((Probe.ACTIVE, Probe.UNEXCEPTED)))
def test_ruff_keeps_ordinary_boolean_literals_on_a_line_with_a_std_payload(
    tmp_path: Path,
    probe: Probe,
) -> None:
    file = PurePosixPath("program.py")
    statement = "label = 'é'; other(True); Start(False)\n"
    text = "from std.result import Ok as Start\n" + statement
    report = dumps((
        positional_value_at(
            tmp_path / file,
            code="FBT003",
            row=2,
            column=statement.index("True") + 1,
        ),
        positional_value_at(
            tmp_path / file,
            code="FBT003",
            row=2,
            column=statement.index("False") + 1,
        ),
    ))

    decoded = ok(ruff_violations(report, root=tmp_path))
    remaining = policy_findings(
        decoded,
        policy=ApiPolicy(role=None, shell=FrozenOrderedSet()),
        root=tmp_path,
        sources=FrozenOrderedDict.of({file: text}),
        probe=probe,
    )

    assert FrozenList(
        (finding.code, finding.line, finding.column) for finding in remaining
    ) == (("FBT003", 2, statement.index("True") + 1),)
