from functools import partial
from importlib import metadata
from typing import Final, Protocol

from std.collections import FrozenOrderedDict
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from checks.plan.package import Package
lazy from checks.plan.package import Loader

LANGUAGES: Final = "standards.languages"


class EntryPoint(Protocol):
    @property
    def value(self) -> str: ...

    def load(self) -> object: ...


def declared(found: object, *, source: str) -> Result[Package, Malformed]:
    match found:
        case Package():
            return Ok(found)
        case _:
            message = f"{source} is no language package; fix: register a Package under {LANGUAGES}"
            return Err(Malformed(message=message))


def loaded(point: EntryPoint) -> Result[Package, Malformed]:
    return declared(point.load(), source=point.value)


def languages() -> OrderedMapping[str, Loader]:
    def by_name(point: metadata.EntryPoint) -> str:
        return point.name

    points = sorted(metadata.entry_points(group=LANGUAGES), key=by_name)
    return FrozenOrderedDict.of_pairs(
        (point.name, partial(loaded, point)) for point in points
    )
