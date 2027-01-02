from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry
from std.collections import FrozenList, FrozenOrderedDict

from tests.installed_api import FILE, diagnostics

RULE: Final = "external-record-dispatch"
TAGS: Final = "type External[T] = Annotated[T, Representation.JSON_EXTERNAL]\n"
MODEL: Final = "def _external_schema(source, *, ref, definitions): ...\n"
EVENTS: Final = """\
from std.record import record as shape

@shape
class AssistantDelta:
    text: str

@shape
class AssistantMessage:
    text: str
"""
DISPATCH: Final = """\
from std.codec import validated as check
from std.result import Err

def output(payload):
    match payload:
        case {"AssistantDelta": body} if len(payload) == 1:
            return check(body, AssistantDelta)
        case {"AssistantMessage": item} if len(payload) == 1:
            return check(item, AssistantMessage)
        case _:
            return Err(Malformed(message="unknown output"))
"""


def reports(
    root: Path,
    source: str = DISPATCH,
    *,
    declarations: str = EVENTS,
    codec: tuple[str, str] = (TAGS, MODEL),
    exceptions: str = "",
) -> Iterator[str]:
    external, model = codec
    return diagnostics(
        root,
        declarations + source,
        rule=RULE,
        files=FrozenOrderedDict.of({
            "events.py": EVENTS,
            "std/result.py": "class Err: ...\n",
            "std/codec/__init__.py": "def validated(value, schema): ...\n",
            "std/codec/json.py": external,
            "std/codec/_model.py": model,
        }),
        exceptions=exceptions,
    )


def test_exact_external_names_preserve_the_choice(tmp_path: Path) -> None:
    [message] = reports(tmp_path)
    assert "AssistantDelta" in message
    assert "AssistantMessage" in message
    assert "json.External[" in message
    assert "validated(" in message
    assert "$type" in message
    assert "one" in message


def test_the_wire_name_matches_the_declaration_through_imports(
    tmp_path: Path,
) -> None:
    imports = "from events import AssistantDelta as Delta, AssistantMessage\n"
    [message] = reports(
        tmp_path,
        DISPATCH.replace("body, AssistantDelta", "body, Delta"),
        declarations=imports,
    )
    assert "AssistantDelta" in message


@pytest.mark.parametrize(
    "source",
    FrozenList(
        DISPATCH.replace('"AssistantDelta"', '"Delta"'),
        DISPATCH.replace("len(payload)", "len(sibling)", 1),
        DISPATCH.replace("len(payload) == 1", "len(payload) >= 1", 1),
        DISPATCH.replace(" if len(payload) == 1", ""),
        DISPATCH.replace("== 1", "== True"),
        DISPATCH.replace("check(body,", "check(other,"),
        DISPATCH.replace("check(body,", "transform(body,"),
        DISPATCH.replace("check(body, AssistantDelta)", "check(body, str)"),
        DISPATCH.replace(
            "check(item, AssistantMessage)", "check(item, AssistantDelta)"
        ),
        DISPATCH.replace("check(body, AssistantDelta)", "check(body, Missing)"),
        DISPATCH.replace(
            "return check(body", "observe(body)\n            return check(body"
        ),
        DISPATCH.replace(
            "return check(body, AssistantDelta)",
            "return check(body, AssistantDelta).mapped(render)",
        ),
        DISPATCH.replace('": body}', '": body, **more}'),
        DISPATCH.replace("case _:", "case {'third': value}:"),
        DISPATCH.replace("def output(payload)", "def output(payload, check)"),
        DISPATCH.replace("def output(payload)", "def output(payload, len)"),
        DISPATCH.replace(
            "def output(payload)", "def output(payload, AssistantDelta)"
        ),
        DISPATCH.replace(
            'case {"AssistantMessage": item} if len(payload) == 1:\n            return check(item, AssistantMessage)\n        ',
            "",
        ),
        'value = validated(payload["AssistantDelta"], AssistantDelta)\n',
    ),
)
def test_unproven_tags_and_extra_processing_are_untouched(
    tmp_path: Path,
    source: str,
) -> None:
    assert not FrozenList.of(reports(tmp_path, source))


def test_unavailable_codec_and_unsupported_records_stay_quiet(
    tmp_path: Path,
) -> None:
    assert not FrozenList.of(reports(tmp_path / "legacy", codec=("", MODEL)))
    assert not FrozenList.of(reports(tmp_path / "missing", codec=(TAGS, "")))
    plain = EVENTS.replace("@shape\n", "")
    assert not FrozenList.of(reports(tmp_path / "ordinary", declarations=plain))
    allowance = entry(FILE.as_posix(), rule=RULE)
    assert not FrozenList.of(
        reports(tmp_path / "excepted", exceptions=allowance)
    )
