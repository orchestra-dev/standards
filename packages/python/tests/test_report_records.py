from ast import parse
from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import entry, ok
from standards_testkit.shells import context
from standards_testkit.worktrees import tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.python import symbol_rules_judged
from standards_python.rules.report_records import findings
lazy from standards_python.rules.source import Finding

ALIASES: Final = """\
from std.record import record as row
from pydantic import ConfigDict, with_config as config
from std.schema import camel, keyed

options = ConfigDict(alias_generator=camel)
"""
TYPES: Final = """\
from typing import TypedDict as Fields
from std.record import record

class Payload(Fields, extra_items=JsonValue):
    fullName: str
    status: str

@record
class Case:
    full_name: str
    status: str
"""
READ: Final = """\
def case_of(payload: Payload) -> Case:
    return Case(full_name=payload.get("fullName"), status=payload.get("status"))
"""


def judged(root: Path, text: str) -> FrozenList[Finding]:
    tree = parse(text)
    kinds = symbol_kinds(tree, file=root / "report.py", root=root)
    return FrozenList(findings(tree, kinds=kinds))


@pytest.mark.parametrize(
    "decorators",
    FrozenList((
        "@config(options)\n@row",
        "@row\n@config(ConfigDict(alias_generator=camel))",
        "@config(strict=True)\n@row(unknown='ignore')",
        "@row()\n@config(options)\n@config(strict=True)",
        "import std.record as records\nimport pydantic as pd\n@pd.with_config(options)\n@records.record",
        "from pydantic.config import with_config\n@row\n@with_config(options)",
    )),
)
def test_pydantic_can_replace_the_record_policy_in_either_order(
    tmp_path: Path,
    decorators: str,
) -> None:
    text = f"{ALIASES}{decorators}\nclass Job:\n    job_limit: int\n"
    (found,) = judged(tmp_path, text)
    assert found.scope == "record-key-policy"
    assert "keyed" in found.message
    assert "unknown" in found.message
    assert "other settings" in found.message


def test_other_types_and_std_key_policies_keep_their_own_settings(
    tmp_path: Path,
) -> None:
    text = (
        ALIASES
        + """\
from typing import TypedDict
@keyed(camel)
@row
class One: ...
@row(unknown="ignore")
@keyed({"job_limit": "jobs"})
class Two: ...
@config(strict=True)
class Lock(TypedDict, closed=True):
    name: str
def local(row):
    @row
    @config(options)
    class Three: ...
def another(config):
    @config(options)
    @row
    class Four: ...
"""
    )
    assert not judged(tmp_path, text)


def test_only_the_report_projection_gets_the_partial_record_guidance(
    tmp_path: Path,
) -> None:
    (found,) = judged(tmp_path, TYPES + READ)
    assert found.scope == "decode-report-record"
    assert 'unknown="ignore"' in found.message
    assert "keyed" in found.message
    assert "Json" in found.message


@pytest.mark.parametrize(
    "operation",
    FrozenList((
        "return payload",
        "return payload.items()",
        "return Case(full_name=payload.get('fullName').strip(), status=payload.get('status'))",
        "return Case(full_name=payload.get('fullName', 'missing'), status=payload.get('status'))",
        "return Case(full_name=payload.get(key), status=payload.get('status'))",
        "return Case(full_name=payload.get('dynamic'), status=payload.get('status'))",
        "return Case(full_name=payload.get('fullName'), status=other.get('status'))",
        "return dict(full_name=payload.get('fullName'), status=payload.get('status'))",
        "return Case(**payload)",
        "return Case(full_name=payload.get('fullName'), status=payload.get('status')) if 'status' in payload else None",
        "publish(payload)\n    return Case(full_name=payload.get('fullName'), status=payload.get('status'))",
    )),
)
def test_conversions_dynamic_keys_and_mapping_consumers_keep_the_payload(
    tmp_path: Path,
    operation: str,
) -> None:
    assert not judged(
        tmp_path, f"{TYPES}def parse_it(payload: Payload):\n    {operation}\n"
    )


def test_closed_schemas_and_ordinary_classes_are_not_partial_records(
    tmp_path: Path,
) -> None:
    text = TYPES + READ
    for changed in (
        text.replace("extra_items=JsonValue", "closed=True"),
        text.replace("@record\n", ""),
        text.replace("payload: Payload", "payload: dict"),
        text.replace("class Payload(Fields", "class Payload(Mapping"),
    ):
        assert not judged(tmp_path, changed)


@pytest.mark.parametrize(
    "report",
    FrozenList((
        TYPES.replace("extra_items=", "total=False, extra_items="),
        TYPES.replace("status: str", "status: OptionalKey[str]", 1),
    )),
)
def test_omissible_keys_keep_their_missing_value_semantics(
    tmp_path: Path,
    report: str,
) -> None:
    text = "from typing import NotRequired as OptionalKey\n" + report + READ
    assert not judged(tmp_path, text)


@pytest.mark.parametrize(
    "args",
    FrozenList(("payload: Payload, /", "*, payload: Payload")),
)
def test_parameter_kind_and_key_order_do_not_change_a_projection(
    tmp_path: Path,
    args: str,
) -> None:
    read = READ.replace("payload: Payload", args)
    report = TYPES.replace(
        "    fullName: str\n    status: str",
        "    status: str\n    fullName: str",
    )
    (found,) = judged(tmp_path, report + read)
    assert found.scope == "decode-report-record"


def test_projection_also_recognizes_literal_subscripts(tmp_path: Path) -> None:
    read = READ.replace('payload.get("status")', 'payload["status"]')
    (found,) = judged(tmp_path, TYPES + read)
    assert found.scope == "decode-report-record"


def test_projection_resolves_imported_shapes_and_owns_its_exception(
    tmp_path: Path,
) -> None:
    reader = "from reports import Payload, Case\n" + READ
    rule = "decode-report-record"
    files = FrozenList(map(PurePosixPath, ("reports.py", "reader.py")))
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            "exceptions.toml": "",
            "reports.py": TYPES,
            "reader.py": reader,
        }),
    )
    given = context(root)
    result = ok(symbol_rules_judged(given, files=files))
    assert FrozenList(
        (str(f.path), f.line) for f in result.findings if f.rule == rule
    ) == (("reader.py", 3),)
    waiver = entry("reader.py", rule=rule) + 'names = ["case_of"]\n'
    write(root, files=FrozenOrderedDict.of({"exceptions.toml": waiver}))
    assert not ok(symbol_rules_judged(given, files=files)).findings
    write(
        root,
        files=FrozenOrderedDict.of({
            "reader.py": reader.replace(
                'payload.get("status")', "normalize(payload)"
            )
        }),
    )
    expired = ok(symbol_rules_judged(given, files=files))
    assert any("matches no finding" in line for line in expired.lines)


def test_the_parent_can_ignore_report_fields_while_the_child_stays_strict(
    tmp_path: Path,
) -> None:
    text = (
        ALIASES
        + """from std.codec import Json
@row
class Site:
    file: str
@row(unknown="ignore")
@keyed(camel)
class Report:
    first_site: Site
def read(text: str):
    return Json(Report).parse(text)
"""
    )
    assert not judged(tmp_path, text)
