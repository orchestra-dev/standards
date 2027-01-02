from ast import parse
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.catalog import supported_kind
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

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
    FrozenList(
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
    ),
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
        "from std.collections import FrozenOrderedSet\n"
        "from reexport import chosen as choice\n"
        "class ChoiceKind:\n"
        "    READY = 1\n"
        "options = FrozenOrderedSet(choice.ready)\n"
        "invalid = [ChoiceKind.READY]\n"
        f"{statement}\n"
    )
    file = tmp_path / "app.py"
    _ = file.write_text(text)
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)

    found = FrozenList.of(
        finding.scope for finding in findings(tree, kinds=kinds, path=file)
    )
    assert found == (DISPATCH_ON_A_KIND_FIELD,) * matches


@pytest.mark.parametrize(
    ("header", "fields", "selection"),
    FrozenList(
        (
            "@record\nclass Row:",
            "stage: choice\n    note: str",
            "row.stage is choice.ready",
        ),
        (
            "class Row:",
            "stage: choice\n    note: str | None",
            "row.stage is choice.ready",
        ),
        (
            "@record\nclass Row:",
            "stage: ChoiceKind\n    note: str | None",
            "row.stage is ChoiceKind.ready",
        ),
        (
            "@record\nclass Row:",
            "stage: Literal[1, 2]\n    note: str | None",
            "row.stage == 1",
        ),
        (
            "class str: pass\n@record\nclass Row:",
            "tag: str\n    note: int | None\n    y: int | None",
            "row.tag == 'text'",
        ),
        (
            "class Row(BaseModel):",
            "state: typing.Literal[1]\n    note: str | None",
            "row.state == 1",
        ),
        (
            "@closed_record\n@record\nclass Row:",
            "stage: choice\n    note: str | None",
            "row.stage is choice.ready",
        ),
    ),
)
def test_a_guard_still_needs_a_supported_record_choice_and_payload(
    tmp_path: Path,
    header: str,
    fields: str,
    selection: str,
) -> None:
    _ = (tmp_path / "choices.py").write_text(
        "from enum import IntEnum\nclass choice(IntEnum):\n    ready = 1\n    done = 2\n"
    )
    text = (
        "from choices import choice\n"
        "import typing\n"
        "class Literal: pass\n"
        "class ChoiceKind: ready = 1\n"
        f"{header}\n    {fields}\n"
        f"def check(row: Row):\n    if {selection} and row.note is None: raise Invalid()\n"
    )
    assert not discriminator_messages(tmp_path, text)


@pytest.mark.parametrize(
    "rule",
    FrozenList(
        DISPATCH_ON_A_KIND_FIELD,
        ENUM_MEMBER_SET,
        RECORD_TAGGED_UNION_DISCRIMINATOR,
    ),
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
SCRIPT_LANGUAGES: Final = FrozenOrderedSet(Language.TYPESCRIPT,
    Language.JAVASCRIPT)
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
    [finding] = outcome.findings
    assert finding.path == PurePosixPath("capabilities.py")
    assert finding.rule == "enum-member-set"
    assert finding.line == 4
    assert "SCRIPT_LANGUAGES" in finding.message
    assert "Language" in finding.message
    assert "mapping" in finding.message
    assert "each member" in finding.message


@pytest.mark.parametrize(
    ("statement", "matches"),
    FrozenList(
        ("group = {L.TYPESCRIPT, Language.JAVASCRIPT}", 1),
        ("group = Unique[L](L.TYPESCRIPT, L.JAVASCRIPT)", 1),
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
        ("group = Unique.of(L)", 0),
        ("group = Unique.of(item for item in L if allowed(item))", 0),
        ("group = L.TYPESCRIPT, L.JAVASCRIPT", 0),
        ("group = [L.TYPESCRIPT, L.JAVASCRIPT]", 0),
        ("group = consume((L.TYPESCRIPT, L.JAVASCRIPT))", 0),
        ("def f():\n    group = {L.TYPESCRIPT, L.JAVASCRIPT}", 0),
        ("class set: pass\ngroup = set((L.TYPESCRIPT, L.JAVASCRIPT))", 0),
        ("class Unique: pass\ngroup = Unique([L.TYPESCRIPT, L.JAVASCRIPT])", 0),
    ),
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
        FrozenList.of(item.rule for item in outcome.findings)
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
    [finding] = outcome.findings
    assert finding.rule == "enum-member-set"
    assert "SCRIPTS" in finding.message


PRODUCT: Final = """\
from std.collections import FrozenList
from std.record import record
from typing import Literal

@record
class BuildContext:
    profile: Literal["test", "verify"]
    rustflags: FrozenList[str] | None = None
"""
TARGETED: Final = """\
from enum import Enum
from typing import Literal as Choice, Optional
from std.record import record
from std.result import Err

class Phase(Enum):
    READING = 1
    DONE = 2

@record
class Request:
    stage: Phase
    channel: Choice["remote", "local"]
    text: str | None
    extra: Optional[int]
"""


def discriminator_messages(tmp_path: Path, text: str) -> OrderedSequence[str]:
    file = tmp_path / "cases.py"
    _ = file.write_text(text)
    tree = parse(text)
    kinds = symbol_kinds(tree, file=file, root=tmp_path)
    return FrozenList.of(
        issue.message
        for issue in findings(tree, kinds=kinds, path=file)
        if issue.scope == RECORD_TAGGED_UNION_DISCRIMINATOR
    )


@pytest.mark.parametrize(
    "caller",
    FrozenList(
        "",
        "def schedule(plan: BuildContext): return submit(plan)",
        """\
def schedule():
    return (
        BuildContext(profile="test"),
        BuildContext(profile="test", rustflags=FrozenList()),
        BuildContext(profile="test", rustflags=FrozenList("-C")),
        BuildContext(profile="verify"),
        BuildContext(profile="verify", rustflags=FrozenList()),
        BuildContext(profile="verify", rustflags=FrozenList("-C")),
    )
""",
        """\
def schedule(plan: BuildContext):
    output = test_dir if plan.profile == "test" else verify_dir
    if plan.rustflags is None:
        return inherit(output)
    return override(output, plan.rustflags)
""",
    ),
)
def test_a_closed_setting_does_not_decide_an_independent_override(
    tmp_path: Path,
    caller: str,
) -> None:
    assert not discriminator_messages(tmp_path, PRODUCT + caller)


@pytest.mark.parametrize(
    ("body", "choice", "field"),
    FrozenList(
        (
            "if row.stage is Phase.DONE and row.text is None: raise ValueError()",
            "stage",
            "text",
        ),
        (
            "if row.extra is not None and row.channel == 'local': return Err(Invalid())",
            "channel",
            "extra",
        ),
        (
            "if row.channel == 'remote':\n        assert row.text is not None",
            "channel",
            "text",
        ),
        (
            "match row.stage:\n        case Phase.DONE:\n            assert row.extra is None",
            "stage",
            "extra",
        ),
    ),
)
def test_a_guard_relates_the_choice_to_a_field_on_that_record(
    tmp_path: Path,
    body: str,
    *,
    choice: str,
    field: str,
) -> None:
    text = TARGETED + f"def validate(row: Request):\n    {body}\n"
    [message] = discriminator_messages(tmp_path, text)
    assert f"`{choice}`" in message
    assert f"`{field}`" in message
    assert "independent" in message


@pytest.mark.parametrize(
    "body",
    FrozenList(
        "if row.stage is Phase.DONE and other.text is None: raise ValueError()",
        "if row.stage is Foreign.DONE and row.text is None: raise ValueError()",
        "if row.channel == 'unknown' and row.text is None: raise ValueError()",
        "if row.channel == 'local' and row.text is None: return default()",
        "if row.channel == 'local' and row.text is None: log()",
        "if row.channel == 'local':\n        assert other.text is not None",
        "if row.channel == 'remote':\n        assert row.missing is not None",
        "if row.channel == 'remote' or row.extra is None: raise ValueError()",
        "if row.stage is Phase.READING and row.text is None: return local.Err(Missing())",
        "if row.channel == 'remote':\n        if row.extra is None: return default()",
        "if row.channel == 'remote':\n        row = other\n        assert row.text is not None",
        "if row.channel == 'remote':\n        assert row.stage is not None",
    ),
)
def test_a_branch_alone_does_not_make_a_variant(
    tmp_path: Path,
    body: str,
) -> None:
    text = TARGETED + f"def check(row: Request, other: Request):\n    {body}\n"
    assert not discriminator_messages(tmp_path, text)


def test_a_method_can_reject_an_impossible_pair(tmp_path: Path) -> None:
    text = (
        TARGETED
        + """
    def validate(self):
        if self.stage is Phase.READING:
            if self.text is None:
                return Err(Missing())
"""
    )
    assert len(discriminator_messages(tmp_path, text)) == 1
    assert not discriminator_messages(
        tmp_path, text.replace("@record", "@closed_record\n@record")
    )


@pytest.mark.parametrize(
    "validation",
    FrozenList(
        "assert symbol.kind is not SymbolKind.CLASS or symbol.name_at is not None",
        "if SymbolKind.CLASS is symbol.kind and symbol.name_at is None: raise Invalid()",
        "match symbol.kind:\n        case SymbolKind.CLASS if symbol.name_at is None: raise Invalid()",
    ),
)
def test_a_symbol_kind_can_require_a_name_position(
    tmp_path: Path,
    validation: str,
) -> None:
    source = f"""\
from enum import Enum
from std.record import record

class SymbolKind(Enum):
    CONTRACT = 1
    CLASS = 2

@record
class Symbol:
    name_at: Position | None
    kind: SymbolKind

def validate(symbol: Symbol):
    {validation}
"""
    [message] = discriminator_messages(tmp_path, source)
    assert "`kind`" in message
    assert "`name_at`" in message


def test_a_literal_tag_can_rule_out_a_typed_dict_key_value(
    tmp_path: Path,
) -> None:
    source = """\
from typing import TypedDict, Literal as Choices
class Row(TypedDict):
    state: Choices[1, 2]
    note: None | str

def check(row: Row):
    if row["state"] == 1 and row["note"] is not None:
        raise ValueError()
"""
    [message] = discriminator_messages(tmp_path, source)
    assert "`state`" in message
    assert "`note`" in message


def test_a_string_tag_needs_a_guard_and_two_nullable_fields(
    tmp_path: Path,
) -> None:
    source = """\
from dataclasses import dataclass

@dataclass(frozen=True)
class Row:
    tag: str
    before: str | None
    after: str | None

def check(row: Row):
    if row.tag == "created" and row.before is not None:
        raise ValueError()
"""
    [message] = discriminator_messages(tmp_path, source)
    assert "`before`" in message
    assert not discriminator_messages(
        tmp_path, source.replace("after: str | None", "after: str")
    )


def test_one_named_waiver_leaves_the_other_proven_dependency(
    tmp_path: Path,
) -> None:
    source = (
        TARGETED
        + """
@record
class Snapshot:
    phase: Phase
    note: str | None

def check(row: Request, other: Snapshot):
    if row.stage is Phase.DONE and row.text is None:
        raise Missing()
    if other.phase is Phase.DONE and other.note is None:
        raise Missing()
"""
    )
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({PurePosixPath("app.py"): source}),
        exceptions=load("""\
[[exception]]
path = "app.py"
rule = "record-tagged-union-discriminator"
names = ["Request"]
reason = "The remote API owns the request layout."
"""),
        index=partial(indexed, root=tmp_path),
    )
    [finding] = outcome.findings
    assert finding.rule == "record-tagged-union-discriminator"
    assert "`note`" in finding.message


def test_an_enum_record_can_be_forwarded_unchanged(tmp_path: Path) -> None:
    source = (
        TARGETED
        + """
def forward(row: Request):
    return submit(row.stage, row.text, row.channel, row.extra)
"""
    )
    assert not discriminator_messages(tmp_path, source)


def test_a_guard_on_an_untyped_receiver_cannot_be_assigned_by_name(
    tmp_path: Path,
) -> None:
    source = (
        TARGETED
        + """
def validate(row):
    if row.stage is Phase.DONE and row.text is None:
        raise Missing()
"""
    )
    assert not discriminator_messages(tmp_path, source)
