from dataclasses import field
from functools import partial
from importlib import metadata
from typing import Final, Protocol, TypedDict, Unpack, final
lazy from collections.abc import Callable, Iterable, Mapping

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

lazy from checks.base.comments import Source
lazy from checks.base.exceptions import ExceptedSources, Issue, RuleId
lazy from checks.base.guidance import Guided
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.sides import Files
lazy from checks.plan.declaration import Check, Context, Tools
lazy from checks.plan.selection import Selection
lazy from checks.plan.skills import CoreSettings, Profile
lazy from checks.plan.tools import Tool
lazy from checks.rules.repository.drift import Snapshot


class Parse(Protocol):
    @staticmethod
    def __call__(file: str, /, *, text: str) -> Source: ...


class Findings(Protocol):
    @staticmethod
    def __call__(
        snapshot: Snapshot,
        /,
        *,
        parsed: Mapping[str, Source],
    ) -> Iterable[Issue]: ...


type Suppressions = Callable[[ExceptedSources], Iterable[Issue]]


class Project(TypedDict, closed=True):
    project: str


class ToolsOf(Protocol):
    @staticmethod
    def __call__(
        standards: str,
        /,
        **project: Unpack[Project],
    ) -> Result[FrozenList[Tool], Malformed]: ...


class Pinned(TypedDict, closed=True):
    pins: Pins


class Unready(Protocol):
    @staticmethod
    def __call__(standards: str, /, **pinned: Unpack[Pinned]) -> str | None: ...


def always_ready(_standards: str, **_: Unpack[Pinned]) -> None:
    return None


@final
@record
class Teaching:
    configs: FrozenList[str] = field(default_factory=FrozenList)
    core_configs: FrozenList[str] = field(default_factory=FrozenList)
    guided: FrozenOrderedDict[RuleId, Guided] = field(
        default_factory=FrozenOrderedDict,
    )
    profiles: FrozenList[Profile] = field(default_factory=FrozenList)
    sources: FrozenList[str] = field(default_factory=FrozenList)


def untaught(_standards: str) -> Teaching:
    return Teaching()


class Part(TypedDict, closed=True):
    part: str


class Cores(Protocol):
    @staticmethod
    def __call__(root: str, /, **part: Unpack[Part]) -> CoreSettings | None: ...


def coreless(_root: str, **_: Unpack[Part]) -> None:
    return None


class Formats(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        path: str,
        text: str,
    ) -> Result[str, Malformed]: ...


@final
@record
class Formatter:
    pin: PinName
    configs: FrozenList[str]
    format: Formats


@final
@record
class Readers:
    parse: Parse
    findings: Findings
    suppressions: Suppressions


def no_packages(_context: Context) -> FrozenList[str]:
    return FrozenList()


@final
@record
class Package:
    language: str
    files: Files
    tools: ToolsOf
    checks: Callable[[Context], FrozenList[Check]]
    toolchain: Callable[[Context], str]
    packages: Callable[[Context], FrozenList[str]] = no_packages
    unready: Unready = always_ready
    command_check_packages: bool = False
    teaching: Callable[[str], Teaching] = untaught
    cores: Cores = coreless
    formatter: Formatter | None = None


type Loader = Callable[[], Result[Package, Malformed]]

LANGUAGES: Final = "standards.languages"


class EntryPoint(Protocol):
    @property
    def value(self) -> str: ...

    def load(self) -> object: ...


def declared(found: object, *, source: str) -> Result[Package, Malformed]:
    if isinstance(found, Package):
        return Ok(found)
    message = f"{source} is no language package; fix: register a Package under {LANGUAGES}"
    return Err(Malformed(message=message))


def loaded(point: EntryPoint) -> Result[Package, Malformed]:
    return declared(point.load(), source=point.value)


def languages() -> FrozenOrderedDict[str, Loader]:
    def by_name(point: metadata.EntryPoint) -> str:
        return point.name

    points = sorted(metadata.entry_points(group=LANGUAGES), key=by_name)
    return FrozenOrderedDict(
        (point.name, partial(loaded, point)) for point in points
    )


@final
@record
class Run:
    package: Package
    selection: Selection
    project: str
    home: str
    pins: Pins
    logs: str
    tools: Tools
    environment: FrozenOrderedDict[str, str]
    languages: FrozenOrderedDict[str, Files]
    test_env: FrozenList[str] = field(default_factory=FrozenList)
    test_files: FrozenList[str] = field(default_factory=FrozenList)
    test_trees: FrozenList[str] = field(default_factory=FrozenList)
