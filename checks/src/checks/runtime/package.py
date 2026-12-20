from dataclasses import field
from functools import partial
from importlib import metadata
from typing import Final, Protocol, TypedDict, Unpack, final, override
lazy from collections.abc import Callable, Iterable
lazy from pathlib import Path, PurePosixPath

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record, stateful
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.effect import Effect

from checks.plan.command_checks import CommandCheckScope, WholeProject
lazy from checks.base.comments import Source
lazy from checks.base.exceptions import ExceptedSources, Issue, RuleId
lazy from checks.base.guidance import Guided
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.sides import Files
lazy from checks.plan.declaration import Check, Command, Context, Tools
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
        parsed: OrderedMapping[str, Source],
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
    part: PurePosixPath


class Cores(Protocol):
    @staticmethod
    def __call__(
        root: Path,
        /,
        **part: Unpack[Part],
    ) -> CoreSettings | None: ...


def coreless(_root: Path, **_: Unpack[Part]) -> None:
    return None


class Formats(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        path: PurePosixPath,
        text: str,
    ) -> Result[str, Malformed]: ...


class Explore(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        targets: OrderedSequence[str],
    ) -> Command | None: ...


@final
@stateful
class Formatter:
    pin: PinName
    configs: FrozenList[str]
    format: Formats

    def _bindings(self) -> FrozenList[object]:
        return FrozenList((
            self.pin,
            self.configs,
            self.format,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Formatter):
            return self._bindings() == other._bindings()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._bindings())


@final
@stateful
class Readers:
    parse: Parse
    findings: Findings
    suppressions: Suppressions


def no_packages(_context: Context) -> FrozenList[str]:
    return FrozenList()


@final
@stateful
class Package:
    language: str
    files: Files
    tools: ToolsOf
    checks: Callable[[Context], Effect[FrozenList[Check]]]
    toolchain: Callable[[Context], str]
    packages: Callable[[Context], Iterable[str]] = no_packages
    unready: Unready = always_ready
    command_check_scope: CommandCheckScope = WholeProject()
    teaching: Callable[[str], Teaching] = untaught
    cores: Cores = coreless
    formatter: Formatter | None = None
    explore: Explore | None = None

    def _bindings(self) -> FrozenList[object]:
        return FrozenList((
            self.language,
            self.files,
            self.tools,
            self.checks,
            self.toolchain,
            self.packages,
            self.unready,
            self.command_check_scope,
            self.teaching,
            self.cores,
            self.formatter,
            self.explore,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Package):
            return self._bindings() == other._bindings()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._bindings())


type Loader = Callable[[], Result[Package, Malformed]]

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
    return FrozenOrderedDict(
        (point.name, partial(loaded, point)) for point in points
    )


@final
@stateful
class Run:
    package: Package
    selection: Selection
    project: Path
    home: Path
    pins: Pins
    logs: Path
    tools: Tools
    environment: FrozenOrderedDict[str, str]
    languages: FrozenOrderedDict[str, Files]
    test_env: FrozenList[str] = field(default_factory=FrozenList)
    test_file_variables: FrozenList[str] = field(default_factory=FrozenList)
    test_trees: FrozenList[str] = field(default_factory=FrozenList)
