from enum import Enum, auto
from typing import Final, Never, TypeIs, final
lazy from collections.abc import Mapping

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Result
from std.schema import JsonValue, Malformed


@final
@record
class Schema[T]:
    name: str


@final
@record
class Wanted:
    schema: Schema[object]
    text: str


type Records = FrozenOrderedDict[Wanted, object]


class _Missing(Enum):
    ABSENT = auto()


ABSENT: Final = _Missing.ABSENT
EMPTY_MAPPING: Final = FrozenOrderedDict[str, Never]()


def is_record[T](
    record: object,
    *,
    records: Records,
    schema: Schema[T],
    source: str,
) -> TypeIs[Result[T, Malformed]]:
    return records.get(Wanted(schema=schema, text=source), ABSENT) is record


def decoded[T](
    records: Records,
    *,
    schema: Schema[T],
    source: str,
    origin: str = "",
) -> Result[T, Malformed]:
    record = records.get(Wanted(schema=schema, text=source))
    if not is_record(record, records=records, schema=schema, source=source):
        return Err(Malformed(message=f"{schema.name} was not staged"))
    match record:
        case Err(error) if origin:
            return Err(error.at(origin))
        case _:
            return record


def recorded[T](
    records: Records,
    *,
    schema: Schema[T],
    source: str | None,
) -> Result[T, Malformed] | None:
    return (
        decoded(records, schema=schema, source=source)
        if source is not None
        else None
    )


def sought(schema: Schema[object], *sources: str | None) -> FrozenList[Wanted]:
    return FrozenList(
        Wanted(schema=schema, text=source)
        for source in sources
        if source is not None
    )


JSON_TABLE: Final[Schema[Mapping[str, JsonValue]]] = Schema(
    name="dict[str, JsonValue]",
)
