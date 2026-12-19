from collections.abc import Mapping, Sequence
from enum import StrEnum, auto
from typing import final
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePosixPath

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from std.codec import toml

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


def identified(
    value: toml.Value, *, identity: str, key: Key
) -> Result[tuple[str, toml.Value], Malformed]:
    match value:
        case Mapping() if isinstance(name := value.get(identity), str) and name:
            return Ok((name, value))
        case _:
            return Err(
                invalid_selection(
                    key, expects=f"rows with a string `{identity}`"
                )
            )


@do
def array_rows(
    values: Sequence[toml.Value], *, identity: str, key: Key
) -> Steps[Mapping[str, toml.Value], Malformed]:
    entries = yield from collected(
        identified(value, identity=identity, key=key) for value in values
    )
    rows = FrozenOrderedDict(entries)
    if len(rows) != len(entries):
        yield from Err(
            invalid_selection(
                key, expects="rows with unique declared identities"
            )
        )
    return rows


def row_children(
    value: toml.Value, *, identity: str, key: Key
) -> Result[Mapping[str, toml.Value], Malformed]:
    match value:
        case Mapping() if not identity:
            return Ok(value)
        case Sequence() if identity and not isinstance(value, str):
            return array_rows(value, identity=identity, key=key)
        case _:
            expects = "an array of tables" if identity else "a table"
            return Err(invalid_selection(key, expects=expects))


def integer(value: toml.Value, *, key: Key) -> Result[Values, Malformed]:
    match value:
        case bool():
            return Err(invalid_selection(key, expects="an integer"))
        case int():
            return Ok(FrozenOrderedDict(((key, value),)))
        case _:
            return Err(invalid_selection(key, expects="an integer"))


@do
def at(
    value: toml.Value,
    *,
    declaration: Declaration,
    key: Key,
) -> Steps[Values, Malformed]:
    if len(key) == len(declaration.select):
        found = yield from integer(value, key=key)
        return found
    segment = declaration.select[len(key)]
    if segment == "*":
        rows = yield from row_children(
            value, identity=declaration.identity, key=key
        )
        selected = yield from collected(
            at(row, declaration=declaration, key=key + FrozenList((name,)))
            for name, row in rows.items()
        )
        return FrozenOrderedDict(
            pair for values in selected for pair in values.items()
        )
    match value:
        case Mapping() if segment in value:
            found = yield from at(
                value[segment],
                declaration=declaration,
                key=key + FrozenList((segment,)),
            )
            return found
        case _:
            return FrozenOrderedDict()


def removed(before: Values, *, after: Values) -> Iterator[Key]:
    return (key for key in before if key not in after)


def relaxed(
    declaration: Declaration, *, before: Values, after: Values
) -> Iterator[Change]:
    return (
        Change(path=declaration.path, key=key, before=old, after=new)
        for key, old in before.items()
        if (new := after.get(key)) is not None
        and (
            new > old
            if declaration.direction is Direction.DECREASE
            else new < old
        )
    )
