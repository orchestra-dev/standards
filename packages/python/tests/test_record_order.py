from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry
from std.collections import FrozenList, FrozenOrderedDict

from tests.installed_api import FILE, diagnostics

RULE: Final = "shadowed-record-variant"
MODEL: Final = """\
def _matched_record(value, candidate): ...
def _matches(value, candidates): ...
"""
IMPORTS: Final = """\
from typing import Literal as Value, Annotated, Union, final
from std.codec import validated as check, decode as read, Json as Document, json
from std.record import record as shape
from std.schema import keyed as keys, camel
from std.result import Ok as Success
"""
EVENT: Final = """\
@shape(unknown="ignore")
class Summary:
    id: int

@shape
class Ready:
    id: int
    kind: Value["ready"]

type Event = Summary | Ready
"""
DIRECT: Final = 'check({"id": 1, "kind": "ready"}, Event)'
PIPE: Final = "text >> read(Document(Event))"


def reports(
    root: Path,
    call: str = DIRECT,
    *,
    schema: str = EVENT,
    model: str = MODEL,
    exceptions: str = "",
) -> Iterator[str]:
    program = IMPORTS + schema + "\ndef parse(text):\n    return " + call + "\n"
    return diagnostics(
        root,
        program,
        rule=RULE,
        files=FrozenOrderedDict.of({
            "std/codec/__init__.py": "def validated(value, schema): ...\ndef decode(schema): ...\nclass Json: ...\n",
            "std/codec/_model.py": model,
            "std/codec/json.py": "type External[T] = T\n",
            "std/schema.py": "def keyed(convert): ...\ndef camel(name): ...\n",
            "std/result.py": "class Ok: ...\n",
            "events.py": IMPORTS + EVENT,
        }),
        exceptions=exceptions,
    )


@pytest.mark.parametrize(
    "call",
    FrozenList(
        DIRECT,
        PIPE,
        "text >> read(Event)",
        'Success({"id": 1, "kind": "ready"}) >> read(Event)',
        "Document(Event).parse(text)",
        "check(text, Summary | Ready)",
        "check(text, Union[Summary, Ready])",
    ),
)
def test_earlier_record_accepts_every_untagged_later_value(
    tmp_path: Path,
    call: str,
) -> None:
    [issue] = reports(tmp_path, call)
    assert "Summary" in issue
    assert "Ready" in issue
    assert "kind" in issue
    assert "Literal" in issue
    assert "validated(" in issue
    assert "decode(Json(" in issue


def test_known_integer_literals_establish_the_same_wire_type(
    tmp_path: Path,
) -> None:
    schema = EVENT.replace("id: int", "id: Value[4]")
    [issue] = reports(tmp_path, PIPE, schema=schema)
    assert "Summary" in issue
    assert "kind" in issue


def test_imported_schema_alias_in_a_pipeline(tmp_path: Path) -> None:
    aliases = "from events import Event as Message\ntype Input = Message\n"
    [issue] = reports(tmp_path, PIPE.replace("Event", "Input"), schema=aliases)
    assert "Summary" in issue
    assert "kind" in issue


def test_shared_keys_and_lost_fields_use_their_wire_names(
    tmp_path: Path,
) -> None:
    shapes = (
        EVENT
        .replace("@shape(", '@keys({"identifier": "eventId"})\n@shape(')
        .replace("id: int", "identifier: int", 1)
        .replace("@shape\n", "@final\n@keys(camel)\n@shape\n")
        .replace("id: int", "event_id: int")
        .replace("kind:", "event_kind:")
    )
    [issue] = reports(tmp_path, PIPE, schema=shapes)
    assert "eventKind" in issue
    assert "event_kind" not in issue


@pytest.mark.parametrize(
    "schema",
    FrozenList(
        EVENT.replace("Summary | Ready", "Ready | Summary"),
        EVENT.replace('(unknown="ignore")', ""),
        EVENT.replace('unknown="ignore"', 'unknown="forbid"'),
        EVENT.replace("id: int", "id: str", 1),
        EVENT.replace("id: int", "id: Value[4]", 1),
        EVENT.replace("id: int", "id: Annotated[int, Range(minimum=2)]", 1),
        EVENT.replace("id: int", "id: Missing"),
        EVENT.replace("id: int", "id: int = 1", 1),
        EVENT.replace("class Summary:", "class Summary(Base):"),
        EVENT.replace(
            "class Ready:", "class Ready:\n    def __post_init__(self): ..."
        ),
        EVENT.replace("class Ready:", "class Ready:\n    code: int = 0"),
        EVENT.replace('    kind: Value["ready"]\n', ""),
        EVENT.replace("id: int", 'id: int\n    kind: Value["summary"]', 1),
        EVENT.replace("@shape(", '@keys({"tag": "kind"})\n@shape(').replace(
            "id: int", 'id: int\n    tag: Value["summary"]', 1
        ),
        EVENT.replace("@shape(", '@keys({"id": "other"})\n@shape('),
        EVENT.replace("@shape(", "@keys(custom)\n@shape("),
        EVENT.replace("@shape(", "@wrapper\n@shape("),
        EVENT.replace("Summary | Ready", "Summary | Ready | Unknown"),
        EVENT.replace("Summary | Ready", "Summary | Ready | None"),
        EVENT.replace("Summary | Ready", "Event | Ready"),
    ),
)
def test_only_proven_coverage_is_reported(tmp_path: Path, schema: str) -> None:
    assert not FrozenList.of(reports(tmp_path, PIPE, schema=schema))


@pytest.mark.parametrize(
    "call",
    FrozenList(
        'check({"$type": "Ready", "id": 1, "kind": "ready"}, Event)',
        """'{"$type":"Ready","id":1,"kind":"ready"}' >> read(Document(Event))""",
        """Document(Event).parse('{"$type":"Ready","id":1,"kind":"ready"}')""",
        'Success({"$type": "Ready", "id": 1, "kind": "ready"}) >> read(Event)',
        "domain.parse(text, Event)",
        "text >> other.read(Document(Event))",
        "Document(Event).render(text)",
        "text >> read(Document(json.External[Event]))",
        "check(text, json.External[Event])",
        "Document(Event)",
        "check(text, Ready)",
    ),
)
def test_tagged_data_and_other_operations_are_untouched(
    tmp_path: Path,
    call: str,
) -> None:
    assert not FrozenList.of(reports(tmp_path, call))


def test_older_codec_and_shadowed_bindings_are_untouched(
    tmp_path: Path,
) -> None:
    assert not FrozenList.of(
        reports(tmp_path, model="def _matched(value, candidates): ...\n")
    )
    assert not FrozenList.of(
        reports(tmp_path, schema=EVENT + "def check(value, schema): ...\n")
    )


def test_named_exception_uses_the_same_diagnostic(tmp_path: Path) -> None:
    exception = entry(FILE.as_posix(), rule=RULE)
    assert not FrozenList.of(reports(tmp_path, exceptions=exception))
