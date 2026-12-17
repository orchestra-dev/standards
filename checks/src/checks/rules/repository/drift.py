from dataclasses import field
from typing import final, override
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePosixPath

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
from std.result import Result
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from checks.base.exceptions import Issue
from checks.base.schema import Records, Schema, decoded
lazy from checks.base.catalog import Catalog


@final
@stateful
class Snapshot:
    files: FrozenList[PurePosixPath]
    project: FrozenOrderedDict[str, str]
    standards: FrozenOrderedDict[str, str]
    resolved: FrozenOrderedDict[str, str]
    records: Records = field(default_factory=FrozenOrderedDict)

    def _values(self) -> FrozenList[object]:
        return FrozenList((
            self.files,
            self.project,
            self.standards,
            self.resolved,
            self.records,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Snapshot):
            return self._values() == other._values()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._values())


@final
@stateful
class Configuration:
    extensions: FrozenList[str]
    project: FrozenList[str]
    standards: FrozenList[str]
    rules: Catalog
    rule_folders: FrozenList[str] = field(default_factory=FrozenList)
    home: str = ""


def recorded[T](
    snapshot: Snapshot,
    *,
    schema: Schema[T],
    source: str | None,
) -> Result[T, Malformed] | None:
    if source is not None:
        return decoded(snapshot.records, schema=schema, source=source)
    return None


def drift(path: PurePosixPath, *, key: str, problem: str, fix: str) -> Issue:
    rule = f"drift:{key}"
    return Issue(
        location=path.as_posix(),
        message=(
            f"{problem}; fix: {fix}, or, if it can't apply, a `{rule}` exception"
            " with its reason"
        ),
        rule=rule,
    )


def refusal(path: PurePosixPath, *, problem: str, fix: str) -> Issue:
    return Issue(location=path.as_posix(), message=f"{problem}; fix: {fix}")


def missing(
    path: PurePosixPath,
    *,
    key: str,
    standard: Iterable[str],
    project: Iterable[str],
) -> Iterator[Issue]:
    found = FrozenOrderedSet(project)
    yield from (
        drift(
            path,
            key=f"{key}:{item}",
            problem=f"{key} lacks `{item}`",
            fix=f"add `{item}` to {key}",
        )
        for item in standard
        if item not in found
    )


def extra(
    path: PurePosixPath,
    *,
    key: str,
    project: Iterable[str],
    standard: Iterable[str],
) -> Iterator[Issue]:
    expected = FrozenOrderedSet(standard)
    yield from (
        drift(
            path,
            key=f"{key}:{item}",
            problem=f"{key} adds `{item}`",
            fix=f"remove `{item}` from {key}",
        )
        for item in project
        if item not in expected
    )


def hidden_settings(
    path: PurePosixPath,
    *,
    prefix: str,
    settings: Iterable[tuple[str, object]],
) -> Iterator[Issue]:
    yield from (
        drift(
            path,
            key=f"{prefix}.{key}",
            problem=f"{prefix}.{key} hides code from checks",
            fix=f"remove {prefix}.{key}",
        )
        for key, value in settings
        if value
    )


def intensity(
    path: PurePosixPath,
    *,
    key: str,
    setting: str,
    standard: OrderedMapping[str, int],
    project: OrderedMapping[str, int],
) -> Iterator[Issue]:
    for name, value in standard.items():
        actual = project.get(name)
        if actual is None or actual < value:
            yield drift(
                path,
                key=f"{key}.{name}",
                problem=f"{key} `{name}` runs fewer than {value} cases",
                fix=f"set its {setting} to at least {value}",
            )


def ceilings(
    path: PurePosixPath,
    *,
    prefix: str,
    standard: OrderedMapping[str, int],
    project: OrderedMapping[str, int],
) -> Iterator[Issue]:
    yield from (
        drift(
            path,
            key=f"{prefix}.{name}",
            problem=f"{prefix}.{name} is above {limit}",
            fix=f"set it to at most {limit}",
        )
        for name, limit in standard.items()
        if project.get(name, limit) > limit
    )
