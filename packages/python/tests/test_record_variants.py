from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.catalog import supported_kind
from standards_testkit.helpers import ok
from standards_testkit.shells import context
from std.collections import FrozenList
lazy from checks.base.values import Finding

from standards_python.languages.python import symbol_rules_judged
from standards_python.rules.catalog import (
    IDENTICAL_RECORD_BRANCHES,
    PYTHON_RULES,
)

RECORDS: Final = """\
from typing import final
from std.record import record as row

@final
@row
class Language:
    name: str
    scope: str
    count: int = 0

@final
@row
class Command:
    name: str
    scope: str
    count: int = 0
"""
CHOICE: Final = """\
from typing import assert_never as unreachable
from records import Language as Left
import records as model

def settled(kind, name, scoped):
    match kind:
        case "check":
            return Left(name=name, scope=scoped.scope)
        case "command":
            return model.Command(name=name, scope=scoped.scope)
        case _:
            unreachable(kind)
"""
LABEL: Final = """\
from typing import Literal, final
from std.record import record

type Origin = Literal["check", "command"]

@final
@record
class Judged:
    status: str

@final
@record
class Recorded: ...

@final
@record
class CheckResult:
    kind: Origin
    name: str
    scope: str
    decision: Judged | Recorded
"""


def reported(root: Path, *, records: str, consumer: str) -> FrozenList[Finding]:
    _ = (root / "pyproject.toml").write_text("")
    _ = (root / "records.py").write_text(records)
    _ = (root / "selection.py").write_text(consumer)
    result = ok(
        symbol_rules_judged(
            context(root),
            files=(PurePosixPath("records.py"), PurePosixPath("selection.py")),
        )
    )
    return FrozenList(result.findings)


def test_the_only_difference_is_the_label_of_the_result(tmp_path: Path) -> None:
    (finding,) = reported(tmp_path, records=RECORDS, consumer=CHOICE)
    assert finding.path == PurePosixPath("selection.py")
    assert finding.line == 6
    assert finding.rule == IDENTICAL_RECORD_BRANCHES
    assert "`Language`, `Command`" in finding.message
    assert "one record" in finding.message
    assert (
        supported_kind(PYTHON_RULES, rule=finding.rule, defined=()) == "rules"
    )


def test_a_label_and_an_independent_decision_pass_the_symbol_rules(
    tmp_path: Path,
) -> None:
    assert not reported(
        tmp_path,
        records=LABEL,
        consumer="""\
from records import CheckResult

def settled(kind, name, scoped, decision):
    return CheckResult(
        kind=kind, name=name, scope=scoped.scope, decision=decision
    )
""",
    )


@pytest.mark.parametrize(
    "branch",
    FrozenList((
        'if kind == "check":\n        return Language(name=name, scope=scope)\n    else:\n        return Command(scope=scope, name=name)',
        'return Language(name=name, scope=scope) if kind == "check" else Command(name=name, scope=scope)',
        'match kind:\n        case "check": return Language(name=name, scope=scope)\n        case _: return Command(name=name, scope=scope)',
    )),
)
def test_branch_syntax_and_keyword_order_do_not_hide_the_same_payload(
    tmp_path: Path,
    branch: str,
) -> None:
    (finding,) = reported(
        tmp_path,
        records=f"{RECORDS}\ndef make(kind, name, scope):\n    {branch}\n",
        consumer="",
    )
    assert finding.rule == IDENTICAL_RECORD_BRANCHES


@pytest.mark.parametrize(
    "changed",
    FrozenList((
        "    scope: bytes\n    count: int = 0",
        "    path: str\n    count: int = 0",
        "    scope: str\n    count: int = 1",
        "    scope: str\n    count: int = 0\n    code: int = 1",
        "    scope: str\n    count: int = 0\n    def shown(self): return self.name",
    )),
)
def test_the_same_call_can_build_variants_with_distinct_contracts(
    tmp_path: Path,
    changed: str,
) -> None:
    before, _, _ = RECORDS.rpartition("    scope: str")
    assert not reported(tmp_path, records=before + changed, consumer=CHOICE)


@pytest.mark.parametrize(
    ("original", "replacement"),
    FrozenList((
        ("model.Command(name=name", "model.Command(name=other"),
        ("model.Command(name=name", "model.Command(name=converted(name)"),
        ("model.Command(name=name", "model.Command(**values"),
        ("model.Command(name=name", "Left(name=name"),
        ("model.Command(name=name", "unknown(name=name"),
        ("name, scoped):", "name, scoped, Left):"),
        ("name, scoped):", "name, scoped, model):"),
        ('case "command":', 'case "command" if allowed:'),
        ('case "command":', 'case ("command", name):'),
        ('case "command":', 'case "command":\n            observe()'),
        ("unreachable(kind)", "return unknown()"),
    )),
)
def test_only_resolved_choices_with_the_same_bindings_are_reported(
    tmp_path: Path,
    original: str,
    replacement: str,
) -> None:
    assert not reported(
        tmp_path,
        records=RECORDS,
        consumer=CHOICE.replace(original, replacement),
    )


def test_a_shared_shape_does_not_make_independent_records_a_choice(
    tmp_path: Path,
) -> None:
    assert not reported(
        tmp_path,
        records=RECORDS,
        consumer="""\
from records import Language, Command

def both(name, scope):
    return Language(name=name, scope=scope), Command(name=name, scope=scope)
""",
    )


def test_payload_free_cases_remain_distinct(tmp_path: Path) -> None:
    assert not reported(
        tmp_path,
        records="""\
from std.record import record
@record
class Recorded: ...
@record
class Recalled: ...
""",
        consumer="""\
from records import Recorded, Recalled
def decided(kind):
    return Recorded() if kind == "recorded" else Recalled()
""",
    )
