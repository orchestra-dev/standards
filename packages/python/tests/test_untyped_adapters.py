from enum import Enum, auto
from typing import Final

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.rules.repository.policy import Policy
from standards_testkit.helpers import entry, posix_paths
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.drift import PYTHON
from tests.policies import policy_run

PATH: Final = "src/settings.py"
IMPORTS: Final = """\
import pydantic as pd
import typing as t
import typing_extensions as te
from pydantic import TypeAdapter
from typing import Annotated, Any, Final
"""


def checked(source: str, exceptions: str | None = None) -> FrozenList[str]:
    texts = FrozenOrderedDict.of({
        PATH: source,
        **(
            FrozenOrderedDict.of({"exceptions.toml": exceptions})
            if exceptions
            else EMPTY_MAPPING
        ),
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards="standards",
            files=posix_paths((PATH,)),
        ),
        texts,
    )
    return outcome.lines


class SchemaTyping(Enum):
    TYPED = auto()
    UNTYPED = auto()


@pytest.mark.parametrize(
    ("schema", "expected"),
    FrozenList(
        ("int | None", SchemaTyping.TYPED),
        ("int | dict", SchemaTyping.UNTYPED),
        ("dict | int", SchemaTyping.UNTYPED),
        ("Annotated[int, Any]", SchemaTyping.TYPED),
        ("Annotated[dict, 'x']", SchemaTyping.UNTYPED),
        ("te.Annotated[dict, 'x']", SchemaTyping.UNTYPED),
        ("Annotated[()]", SchemaTyping.UNTYPED),
        ("Annotated[int]", SchemaTyping.TYPED),
        ("t.Mapping[str, t.Any]", SchemaTyping.UNTYPED),
        ("t.Mapping[str, int]", SchemaTyping.TYPED),
        ("list[int]", SchemaTyping.TYPED),
        ("factory()", SchemaTyping.TYPED),
    ),
)
def test_a_schema_is_untyped_when_any_part_is_a_bare_type(
    schema: str,
    *,
    expected: SchemaTyping,
) -> None:
    lines = checked(f"{IMPORTS}adapter = pd.TypeAdapter({schema})\n")
    assert lines == (
        (
            (
                f"{PATH}:6: [record-format] untyped decoder; fix: supply a schema"
                " that declares the payload and its field types"
            ),
            "Found 1 issues",
        )
        if expected is SchemaTyping.UNTYPED
        else ("All checks passed",)
    )


def test_every_call_is_checked_after_one_that_decodes_nothing() -> None:
    source = (
        f"{IMPORTS}print(1)\nfactory()(dict)\nadapter = TypeAdapter(dict)\n"
    )
    findings = checked(source)
    assert next(iter(findings)).startswith(f"{PATH}:8: ")


def test_a_record_format_exception_covers_an_untyped_decoder() -> None:
    source = f"{IMPORTS}adapter = TypeAdapter(dict)\n"
    excepted = entry(PATH, rule="record-format", reason="vendor payload")
    assert checked(source, excepted) == ("All checks passed",)


def test_a_file_that_does_not_parse_has_no_untyped_decoder() -> None:
    lines = checked("adapter = TypeAdapter(dict\n")
    assert not any("untyped decoder" in line for line in lines)


def test_direct_adapters_require_a_declared_schema() -> None:
    path = "src/settings.py"
    source = """\
from pydantic import TypeAdapter as Adapter
from typing import Any as Wildcard

adapter = Adapter(type=dict[str, Wildcard])
bare = Adapter(list)
typed = Adapter(dict[str, list[int]])
"""
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards="standards",
            files=posix_paths((path,)),
        ),
        FrozenOrderedDict.of({path: source}),
    )
    assert outcome.status == 1
    assert FrozenList.of(
        line_number
        for _, line_number, _ in (
            line.split(":", maxsplit=2) for line in outcome.lines[:-1]
        )
    ) == ("4", "5")


def test_a_schema_declared_as_a_model_is_allowed() -> None:
    path = "src/settings.py"
    source = """\
import pydantic as pd

class Settings(pd.BaseModel):
    retries: int

adapter = pd.TypeAdapter(Settings)
"""
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards="standards",
            files=posix_paths((path,)),
        ),
        FrozenOrderedDict.of({path: source}),
    )
    assert outcome.status == 0


def test_msgspec_requires_the_payload_type_on_functions_and_decoders() -> None:
    path = "src/codec.py"
    source = """from msgspec import json as codec
from msgspec.msgpack import Decoder as Reader

raw = codec.decode(data)
bare = Reader()
typed = codec.decode(data, type=Settings)
reader = Reader(Settings)
"""
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards="standards",
            files=posix_paths((path,)),
        ),
        FrozenOrderedDict.of({path: source}),
    )
    assert FrozenList.of(
        location
        for location, _, _ in (
            line.partition(": [") for line in outcome.lines[:-1]
        )
    ) == ("src/codec.py:4", "src/codec.py:5")
