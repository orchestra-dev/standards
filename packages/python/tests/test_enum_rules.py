from ast import parse
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.catalog import supported_kind
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import indexed
from standards_python.rules.catalog import (
    DISPATCH_ON_A_KIND_FIELD,
    ENUM_MEMBER_SET,
    PYTHON_RULES,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
)
from standards_python.rules.enum_rules import findings
from standards_python.rules.symbol_rules import run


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
    FrozenList((
        DISPATCH_ON_A_KIND_FIELD,
        ENUM_MEMBER_SET,
        RECORD_TAGGED_UNION_DISCRIMINATOR,
    )),
)
def test_the_enum_rule_ids_accept_exceptions(rule: str) -> None:
    assert supported_kind(PYTHON_RULES, rule=rule, defined=()) == "rules"


LANGUAGES: Final = """\
from enum import StrEnum, auto

class Language(StrEnum):
    TYPESCRIPT = auto()
    JAVASCRIPT = auto()
    PYTHON = auto()
"""
IMPORTS: Final = """\
from typing import Final
from std.collections import FrozenOrderedSet
from tree import Language
"""


def test_the_enum_owns_the_script_classification(tmp_path: Path) -> None:
    _ = (tmp_path / "tree.py").write_text(LANGUAGES)
    source = (
        IMPORTS
        + """\
SCRIPT_LANGUAGES: Final = FrozenOrderedSet((
    Language.TYPESCRIPT,
    Language.JAVASCRIPT,
))
"""
    )
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({
            PurePosixPath("tree.py"): LANGUAGES,
            PurePosixPath("capabilities.py"): source,
        }),
        exceptions=load(None),
        index=partial(indexed, root=tmp_path),
    )
    (finding,) = outcome.findings
    assert finding.path == PurePosixPath("capabilities.py")
    assert finding.rule == "enum-member-set"
    assert finding.line == 4
    assert "SCRIPT_LANGUAGES" in finding.message
    assert "Language" in finding.message
    assert "mapping" in finding.message
    assert "each member" in finding.message


@pytest.mark.parametrize(
    ("statement", "matches"),
    FrozenList((
        ("group = {L.TYPESCRIPT, Language.JAVASCRIPT}", 1),
        ("group = Unique[L]([L.TYPESCRIPT, L.JAVASCRIPT])", 1),
        ("group = frozen({L.TYPESCRIPT, L.JAVASCRIPT})", 1),
        ("group = set((L.TYPESCRIPT, L.JAVASCRIPT))", 1),
        ("group = {L.TYPESCRIPT, L.JAVASCRIPT, L.PYTHON}", 1),
        ("group = {L.TYPESCRIPT}", 0),
        ("group = {L.TYPESCRIPT, Language.TYPESCRIPT}", 0),
        ("group = {L.TYPESCRIPT, Role.DATA}", 0),
        ("group = {L.TYPESCRIPT, L.MISSING}", 0),
        ("group = {L.TYPESCRIPT, dynamic}", 0),
        ("group = {L.TYPESCRIPT, L.JAVASCRIPT, *more}", 0),
        ("group = {Labels.LEFT, Labels.RIGHT}", 0),
        ("group = {L.TYPESCRIPT: L.JAVASCRIPT}", 0),
        ("group = Unique(L)", 0),
        ("group = Unique(item for item in L if allowed(item))", 0),
        ("group = L.TYPESCRIPT, L.JAVASCRIPT", 0),
        ("group = [L.TYPESCRIPT, L.JAVASCRIPT]", 0),
        ("group = consume((L.TYPESCRIPT, L.JAVASCRIPT))", 0),
        ("def f():\n    group = {L.TYPESCRIPT, L.JAVASCRIPT}", 0),
        ("class set: pass\ngroup = set((L.TYPESCRIPT, L.JAVASCRIPT))", 0),
        ("class Unique: pass\ngroup = Unique([L.TYPESCRIPT, L.JAVASCRIPT])", 0),
    )),
)
def test_only_explicit_sets_of_one_project_enum_are_reported(
    tmp_path: Path,
    statement: str,
    *,
    matches: int,
) -> None:
    _ = (tmp_path / "tree.py").write_text(LANGUAGES)
    _ = (tmp_path / "names.py").write_text("from tree import Language as L\n")
    source = (
        IMPORTS
        + """\
from names import L
from enum import Enum
from builtins import frozenset as frozen
from std.collections import FrozenOrderedSet as Unique
class Role(Enum):
    DATA = 1
class Labels:
    LEFT = 1
    RIGHT = 2
"""
        + statement
    )
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({
            PurePosixPath("tree.py"): LANGUAGES,
            PurePosixPath("queries.pyw"): source,
        }),
        exceptions=load(None),
        index=partial(indexed, root=tmp_path),
    )
    assert (
        FrozenList(item.rule for item in outcome.findings)
        == ("enum-member-set",) * matches
    )


def test_test_inputs_and_foreign_enums_do_not_need_domain_metadata(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "vendor.py").write_text(LANGUAGES)
    source = "selected = {Language.TYPESCRIPT, Language.JAVASCRIPT}\n"
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({
            PurePosixPath("test_selection.py"): LANGUAGES + source,
            PurePosixPath("app.py"): "from vendor import Language\n" + source,
        }),
        exceptions=load(None),
        index=partial(indexed, root=tmp_path),
    )
    assert not outcome.findings


def test_a_named_exception_applies_to_one_enum_set(tmp_path: Path) -> None:
    source = (
        LANGUAGES
        + """\
REQUEST = {Language.TYPESCRIPT, Language.PYTHON}
SCRIPTS = {Language.TYPESCRIPT, Language.JAVASCRIPT}
"""
    )
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({PurePosixPath("app.py"): source}),
        exceptions=load("""\
[[exception]]
path = "app.py"
rule = "enum-member-set"
names = ["REQUEST"]
reason = "The external API asks for these two languages together."
"""),
        index=partial(indexed, root=tmp_path),
    )
    (finding,) = outcome.findings
    assert finding.rule == "enum-member-set"
    assert "SCRIPTS" in finding.message
