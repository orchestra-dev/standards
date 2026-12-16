from typing import Final

from standards_testkit.declarations import declared_schema_names
from standards_testkit.helpers import entry, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok
from std.schema import Malformed

import checks.base
import checks.plan
import checks.rules.repository
from checks.base.exceptions import (
    EXCEPTION_DOCUMENT,
    ExceptionsFile,
    ExceptionTable,
)
from checks.base.package_json import PACKAGE_MANIFEST
from checks.base.schema import JSON_TABLE, Wanted, decoded, recorded, sought
from checks.runtime import schemas
from checks.runtime.schemas import DECODERS, decode
from tests.texts import glob, known, staged
lazy from checks.base.schema import Records

CORE: Final = (checks.base, checks.plan, checks.rules.repository)
TABLE: Final = '{"a": 1}'
COMMENTED: Final = '{"a": 1} // one'
REFUSED: Final = Malformed(
    message=(
        "Invalid JSON for Value: invalid JSON: Extra data: line 1 column 10 (char 9)"
    )
)
NOT_A_TABLE: Final = Malformed(
    message="Invalid data for FrozenOrderedDict: expected an object"
)
KEPT: Final = Ok(FrozenOrderedDict.of({"kept": True}))
A_IS_ONE: Final = Ok(FrozenOrderedDict.of({"a": 1}))


def test_the_core_knows_every_schema_it_declares_but_package_json() -> None:
    declared = declared_schema_names(*CORE)
    assert sorted(declared) == sorted((*DECODERS, PACKAGE_MANIFEST.name))


def test_a_schema_is_decoded_from_the_form_it_declares() -> None:
    assert (
        decode(DECODERS, wanted=Wanted(schema=JSON_TABLE, text=TABLE))
        == A_IS_ONE
    )
    assert decode(
        DECODERS,
        wanted=Wanted(schema=JSON_TABLE, text=COMMENTED),
    ) == Err(REFUSED)
    document = decode(
        DECODERS,
        wanted=Wanted(
            schema=EXCEPTION_DOCUMENT,
            text=entry("a.py", rule="comment"),
        ),
    )
    table = ExceptionTable(path=glob("a.py"), rule="comment", reason="r")
    assert document == Ok(ExceptionsFile(tables=FrozenList((table,))))
    assert decode(
        DECODERS,
        wanted=Wanted(schema=EXCEPTION_DOCUMENT, text="[[exception]"),
    ) == Err(
        Malformed(
            message="Invalid data for Text: invalid TOML at line 1, column 12"
        )
    )


def test_staged_json_tables_freeze_nested_arrays_and_objects() -> None:
    text = '{"nested":[{"answer":42},true,null]}'
    staged_table = ok(
        decoded(
            known(FrozenList(sought(JSON_TABLE, text))),
            schema=JSON_TABLE,
            source=text,
        )
    )
    assert type(staged_table) is FrozenOrderedDict
    nested = staged_table.get("nested")
    assert isinstance(nested, FrozenList)
    child, flag, empty = nested
    assert isinstance(child, FrozenOrderedDict)
    assert child.get("answer") == 42
    assert flag is True
    assert empty is None


def test_records_keep_what_is_known_and_add_what_is_wanted() -> None:
    first = Wanted(schema=JSON_TABLE, text=TABLE)
    stale: Records = FrozenOrderedDict.of({first: KEPT})
    second = Wanted(schema=JSON_TABLE, text="[1]")
    records = schemas.decoded(
        DECODERS,
        wanted=FrozenList((first, second)),
        held=stale,
    )
    assert records == FrozenOrderedDict.of({
        first: KEPT,
        second: Err(NOT_A_TABLE),
    })
    assert decoded(records, schema=JSON_TABLE, source=TABLE) == KEPT
    assert known(FrozenList((first,))) == FrozenOrderedDict.of({
        first: A_IS_ONE
    })


def nested(records: Records) -> FrozenList[Wanted]:
    outer = Wanted(schema=JSON_TABLE, text='{"inner": "{}"}')
    if outer not in records:
        return FrozenList((outer,))
    table = ok(decoded(records, schema=JSON_TABLE, source=outer.text))
    return FrozenList((
        outer,
        Wanted(schema=JSON_TABLE, text=str(table.get("inner"))),
    ))


def test_staging_decodes_until_nothing_new_is_wanted() -> None:
    records = staged(nested)
    assert records == FrozenOrderedDict.of({
        Wanted(schema=JSON_TABLE, text='{"inner": "{}"}'): Ok(
            FrozenOrderedDict.of({"inner": "{}"}),
        ),
        Wanted(schema=JSON_TABLE, text="{}"): Ok(FrozenOrderedDict()),
    })
    assert schemas.staged(DECODERS, want=nested, held=records) == records


def test_a_text_that_was_not_read_is_not_decoded() -> None:
    assert FrozenList(sought(JSON_TABLE, None, TABLE)) == (
        Wanted(schema=JSON_TABLE, text=TABLE),
    )
    records = known(FrozenList(sought(JSON_TABLE, TABLE)))
    assert recorded(records, schema=JSON_TABLE, source=None) is None
    assert recorded(records, schema=JSON_TABLE, source=TABLE) == A_IS_ONE


def test_a_record_the_shell_did_not_decode_is_malformed() -> None:
    assert decoded(FrozenOrderedDict(), schema=JSON_TABLE, source=TABLE) == Err(
        Malformed(message="dict[str, JsonValue] was not staged"),
    )


def test_a_malformed_record_is_refused_where_the_core_needs_it() -> None:
    records = known(FrozenList(sought(JSON_TABLE, COMMENTED, TABLE)))
    assert (
        decoded(records, schema=JSON_TABLE, source=TABLE, origin="a.json")
        == A_IS_ONE
    )
    assert decoded(records, schema=JSON_TABLE, source=COMMENTED) == Err(REFUSED)
    assert decoded(
        records,
        schema=JSON_TABLE,
        source=COMMENTED,
        origin="a.json",
    ) == Err(Malformed(message=f"a.json: {REFUSED.message}"))


def test_a_record_decoded_as_null_is_known() -> None:
    records: Records = FrozenOrderedDict.of({
        Wanted(schema=JSON_TABLE, text="null"): Ok(None),
    })
    assert decoded(records, schema=JSON_TABLE, source="null") == Ok(None)
