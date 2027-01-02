from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available, project_index
from standards_python.rules import std_api, symbol_rules

FILE: Final = PurePosixPath("src/app/reader.py")
RULE: Final = "copied-record-defaults"
SINGLE: Final = "validate-parsed-value"
IMPORTS: Final = """\
from std.record import fields as members, MISSING as required, field
from std.collections import FrozenOrderedDict as Table, FrozenList
from std.result import Ok
from std.runtime import run
from std.codec import validated as checked, decode
from std.record import record
from options import Settings as Other
"""
SCHEMA: Final = """\
@record
class Settings:
    name: str
    depth: int = 1
    tags: FrozenList[str] = FrozenList()
"""
DEFAULTS: Final = "{f.name: f.default for f in members(Settings) if f.default is not required}"
BODY: Final = """\
def parse(values):
    defaults = {f.name: f.default for f in members(Settings) if f.default is not required}
    return checked(defaults | values, Settings)
"""
PIPE: Final = "Ok(defaults | values) >> decode(Settings)"
PROGRAM: Final = "checked(defaults | values, Settings)"
DECODE: Final = """\
def _declared_default(node, key): ...
def schema_items(node, transform): ...
"""


def findings(
    root: Path,
    body: str = BODY,
    *,
    schema: str = SCHEMA,
    api: str = DECODE,
    exceptions: str = "",
) -> Iterator[str]:
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/codec.py": "def validated(value, schema): ...\ndef decode(schema): ...\n",
            "std/_decode.py": api,
            "std/record.py": "def record(cls): ...\ndef fields(record): ...\nMISSING = object()\n",
            "std/result.py": "class Ok: ...\n",
            "std/runtime.py": "def run(work): ...\n",
            "std/collections.py": "class FrozenList: ...\nclass FrozenOrderedDict: ...\n",
            "options.py": "from std.record import record\nfrom std.collections import FrozenList\n"
            + SCHEMA,
        }),
    )
    provided = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    verdict = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({FILE: IMPORTS + schema + body}),
        exceptions=load(exceptions),
        index=project_index(root),
        policy=symbol_rules.Policy(provided=provided),
    )
    return (
        str(item.rule)
        for item in verdict.findings
        if item.rule in {RULE, SINGLE}
    )


@pytest.mark.parametrize(
    "body",
    FrozenList(
        BODY,
        BODY.replace("Settings", "Other"),
        BODY.replace(
            DEFAULTS,
            "Table.of_pairs((f.name, f.default) for f in members(Settings) if f.default is not required)",
        ),
        BODY.replace(
            DEFAULTS,
            "Table[str, object].of_pairs((f.name, f.default) for f in members(Settings) if f.default is not required)",
        ),
        BODY.replace(
            DEFAULTS,
            'Table.of({"depth": Settings.__dataclass_fields__["depth"].default})',
        ),
        BODY.replace(
            DEFAULTS,
            '{"depth": Settings.__dataclass_fields__["depth"].default}',
        ),
        BODY.replace("defaults | values", "defaults | supplied").replace(
            "parse(values)", "parse(supplied)"
        ),
        BODY.replace(PROGRAM, PIPE),
        BODY.replace(PROGRAM, PIPE + " >> process"),
        BODY.replace(PROGRAM, "run(" + PIPE + ")"),
        BODY.replace(PROGRAM, "(" + PIPE + ") > run"),
    ),
)
def test_copied_defaults_give_one_remedy(tmp_path: Path, body: str) -> None:
    assert FrozenList.of(findings(tmp_path, body)) == FrozenList(RULE)


@pytest.mark.parametrize(
    ("old", "new"),
    FrozenList(
        ("defaults | values", "values | defaults"),
        ("f.name: f.default", "**f.default"),
        ("f.name: f.default", "f.name: None"),
        ("defaults | values", "profile | values"),
        ("defaults | values", "defaults | environment | values"),
        ("defaults | values", "defaults | read()"),
        ("members(Settings)", "members(Other)"),
        ("values, Settings", "values, Other"),
        ("values, Settings", "values, schema"),
        ("f.name: f.default", "f.name: f.default_factory()"),
        ("f.name: f.default", "f.name: f.metadata"),
        ("f.name: f.default", "f.name: item.default"),
        ("f.name: f.default", "f.alias: f.default"),
        (" is not required", " is required"),
        (" is not required", " is not missing"),
        (" if f.default is not required", ""),
        ("parse(values)", "parse(values, members)"),
        ("parse(values)", "parse(values, Settings)"),
        ("parse(values)", "parse(values, checked)"),
        ("    return", "    defaults.update(profile)\n    return"),
        ("    return", "    external(defaults)\n    return"),
        (DEFAULTS, '{"depth": 1}'),
        (DEFAULTS, '{"depth": Settings.__dataclass_fields__["name"].default}'),
        (DEFAULTS, '{"depth": Other.__dataclass_fields__["depth"].default}'),
        (
            DEFAULTS,
            '{"depth": Settings.__dataclass_fields__["depth"].default, **profile}',
        ),
        (
            DEFAULTS,
            '{"depth": Settings.__dataclass_fields__["depth"].default, "other": True}',
        ),
        (DEFAULTS, '{"name": Settings.__dataclass_fields__["name"].default}'),
        (DEFAULTS, "defaults_for(Settings)"),
        (DEFAULTS, "profiles[command]"),
        (PROGRAM, "checked(values, Settings)"),
    ),
)
def test_independent_sources_and_metadata_keep_their_meaning(
    tmp_path: Path,
    old: str,
    new: str,
) -> None:
    modified = BODY.replace(old, new)
    assert not FrozenList.of(findings(tmp_path, modified))


@pytest.mark.parametrize(
    "schema",
    FrozenList(
        SCHEMA.replace("FrozenList()", "field(default_factory=FrozenList)"),
        SCHEMA.replace("FrozenList()", "dynamic()"),
        SCHEMA.replace("@record", "@unresolved"),
        SCHEMA.replace("= 1", "").replace("= FrozenList()", ""),
        SCHEMA.replace("Settings:", "Settings(Parent):"),
    ),
)
def test_only_uses_records_with_fixed_defaults(
    tmp_path: Path,
    schema: str,
) -> None:
    assert not FrozenList.of(findings(tmp_path, schema=schema))


def test_without_the_default_fix_only_validation_guidance_applies(
    tmp_path: Path,
) -> None:
    older = DECODE.replace("_declared_default", "other")
    assert not FrozenList.of(findings(tmp_path, api=older))
    runtime = BODY.replace(PROGRAM, "run(" + PIPE + ")")
    assert FrozenList.of(findings(tmp_path, runtime, api=older)) == FrozenList(
        SINGLE
    )


def test_omission_advice_can_be_scoped_to_one_parser(tmp_path: Path) -> None:
    note = entry(str(FILE), rule=RULE) + 'names = ["parse"]\n'
    another = BODY.replace("def parse", "def other")
    assert FrozenList.of(
        findings(tmp_path, BODY + another, exceptions=note)
    ) == FrozenList(RULE)
