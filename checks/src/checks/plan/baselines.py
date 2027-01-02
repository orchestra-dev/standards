from enum import StrEnum, auto
from itertools import islice
from typing import TypeIs, final
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePosixPath

from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.record import record
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from std.codec import TomlTable, TomlValue

type Key = FrozenList[str]
type Values = FrozenOrderedDict[Key, int]


class Direction(StrEnum):
    DECREASE = auto()
    INCREASE = auto()


@final
@record
class Declaration:
    path: PurePosixPath
    select: Key
    direction: Direction
    identity: str = ""


@final
@record
class Change:
    path: PurePosixPath
    key: Key
    before: int
    after: int


def key_name(key: Iterable[str]) -> str:
    return " / ".join(key)


def invalid_selection(key: Key, *, expects: str) -> Malformed:
    return Malformed(message=f"`{key_name(key)}` must hold {expects}")


def is_table(value: TomlValue) -> TypeIs[TomlTable]:
    match value:
        case {}:
            return True
        case _:
            return False


def identified(
    value: TomlValue,
    *,
    identity: str,
    key: Key,
) -> Result[tuple[str, TomlValue], Malformed]:
    match value:
        case _ if (
            is_table(value)
            and isinstance(name := value.get(identity), str)
            and name
        ):
            return Ok((name, value))
        case _:
            return Err(
                invalid_selection(
                    key, expects=f"rows with a string `{identity}`"
                )
            )


@do
def array_rows(
    values: Iterable[TomlValue],
    *,
    identity: str,
    key: Key,
) -> Steps[OrderedMapping[str, TomlValue], Malformed]:
    entries = yield from collected(
        identified(value, identity=identity, key=key) for value in values
    )
    rows = FrozenOrderedDict.of_pairs(entries)
    if len(rows) != len(entries):
        yield from Err(
            invalid_selection(
                key, expects="rows with unique declared identities"
            )
        )
    return rows


def row_children(
    value: TomlValue,
    *,
    identity: str,
    key: Key,
) -> Result[OrderedMapping[str, TomlValue], Malformed]:
    match value:
        case _ if not identity and is_table(value):
            return Ok(FrozenOrderedDict.of(value))
        case [*rows] if identity:
            return array_rows(rows, identity=identity, key=key)
        case _:
            expects = "an array of tables" if identity else "a table"
            return Err(invalid_selection(key, expects=expects))


def integer(value: TomlValue, *, key: Key) -> Result[Values, Malformed]:
    match value:
        case bool():
            return Err(invalid_selection(key, expects="an integer"))
        case int():
            return Ok(FrozenOrderedDict((key, value)))
        case _:
            return Err(invalid_selection(key, expects="an integer"))


@do
def at(
    value: TomlValue,
    *,
    declaration: Declaration,
    key: Key,
) -> Steps[Values, Malformed]:
    depth = len(key)
    if depth == len(declaration.select):
        found = yield from integer(value, key=key)
        return found
    segment = next(islice(declaration.select, depth, None))
    if segment == "*":
        rows = yield from row_children(
            value, identity=declaration.identity, key=key
        )
        selected = yield from collected(
            at(row, declaration=declaration, key=key + FrozenList(name))
            for name, row in rows.items()
        )
        return FrozenOrderedDict.of_pairs(
            pair for values in selected for pair in values.items()
        )
    match value:
        case _ if is_table(value) and (child := value.get(segment)) is not None:
            found = yield from at(
                child,
                declaration=declaration,
                key=key + FrozenList(segment),
            )
            return found
        case _:
            return FrozenOrderedDict()


def removed(before: Values, *, after: Values) -> Iterator[Key]:
    return (key for key in before if key not in after)


def relaxed(
    declaration: Declaration,
    *,
    before: Values,
    after: Values,
) -> Iterator[Change]:
    return (
        Change(path=declaration.path, key=key, before=old, after=new)
        for key, old in before.items()
        if (new := after.get(key)) is not None
        and (
            (declaration.direction is Direction.DECREASE and new > old)
            or (declaration.direction is Direction.INCREASE and new < old)
        )
    )
