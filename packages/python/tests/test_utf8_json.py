from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.utf8_json import findings

ADAPTER: Final = """from std.codec import Json as Document
from std.result import Ok as Success, Err as Error, catching as capture
from std.schema import Malformed as Invalid
from typing import assert_never


def listing[T](data: bytes, schema: type[T]):
    match utf8 := capture(UnicodeDecodeError)(data.decode)():
        case Success(text):
            return Document(schema).parse(text)
        case Error(error):
            return Error(Invalid(message=f"Invalid UTF-8 at byte {error.start}"))
        case _:
            assert_never(utf8)
"""
PARSE: Final = "Document(schema).parse(text)"
OLDER: Final = "from std.decode import decoded_json as parsed\n"


def messages(source: str) -> OrderedSequence[str]:
    tree = parse(source)
    kinds = indexed(tree, PurePosixPath("listing.py"), root=Path.cwd())
    return FrozenList(item.message for item in findings(tree, kinds=kinds))


@pytest.mark.parametrize("encoding", FrozenList(("", '"utf-8"', "'UTF8'")))
def test_guides_a_strict_decoder_and_keeps_the_status_check_first(
    encoding: str,
) -> None:
    source = ADAPTER.replace("data.decode)()", f"data.decode)({encoding})")
    (message,) = messages(source)
    assert "decode(Utf8) >> decode(Json(Schema))" in message
    assert "status" in message
    assert "stderr" in message
    assert "Utf8.parse(data)" in message


def test_the_older_typed_json_reader_can_be_aliased_but_not_shadowed() -> None:
    source = OLDER + ADAPTER.replace(PARSE, "parsed(text, schema)")
    (message,) = messages(source)
    assert "decode(Utf8)" in message
    assert not messages(source.replace("data: bytes", "parsed, data: bytes"))
    assert not messages(source.replace("std.decode", "vendor.decode"))


@pytest.mark.parametrize(
    ("old", "new"),
    FrozenList((
        ("data: bytes", "data"),
        ("data: bytes", "data: Message"),
        ("data: bytes", "data: bytes | str"),
        ("data.decode", "other.decode"),
        ("data.decode)()", "data.decode)('ascii')"),
        ("data.decode)()", "data.decode)(errors='replace')"),
        ("capture(UnicodeDecodeError)", "capture(ValueError)"),
        ("case Error(error)", "case Error(error) if log"),
        ("case Success(text)", "case Success(other)"),
        ("return Error(Invalid", "return Other(Invalid"),
        ("Invalid UTF-8", "unexpected input"),
        ("error.start", "error.end"),
        ("error.start", "other.start"),
        ("error.start", "error.start + 1"),
        ("std.result", "app.result"),
        ("std.schema", "app.schema"),
        ("std.codec", "app.codec"),
        ("data: bytes", "Document, data: bytes"),
        ("data: bytes", "capture, data: bytes"),
        ("data: bytes", "UnicodeDecodeError, data: bytes"),
        ("data: bytes", "bytes, data: bytes"),
        (PARSE, "Document(schema).parse(other)"),
        (PARSE, "Document.parse(text)"),
        (PARSE, "json.loads(text)"),
        (PARSE, "Success(text)"),
    )),
)
def test_different_decoding_and_error_contracts_stay_with_the_caller(
    old: str,
    new: str,
) -> None:
    assert not messages(ADAPTER.replace(old, new))


def test_raw_loads_belongs_to_the_existing_loader_diagnostic() -> None:
    source = """import json
def listing(done):
    return json.loads(done.stdout.decode("utf-8"))
"""
    assert not messages(source)
    assert not messages(
        "from std.codec import decode, Utf8, Json\nlisting = decode(Utf8) >> decode(Json(Schema))"
    )
