from dataclasses import field
from pathlib import PurePosixPath
from typing import Protocol, final, override
lazy from collections.abc import Callable, Iterable
lazy from pathlib import Path

from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful
from std.result import Result
from std.schema import Malformed
lazy from librarian.shell.interfaces.digests import DirectoryReads
lazy from std.collections import OrderedSequence
lazy from std.effect import Effect

from checks.plan.command_checks import CommandCheckScope, WholeProject
from checks.plan.skills import Formatter, Teaching
lazy from checks.base.pins import Pins
lazy from checks.base.sides import Files
lazy from checks.plan.declaration import (
    AdapterSource,
    Check,
    Command,
    Context,
    Tools,
)
lazy from checks.plan.selection import Selection
lazy from checks.plan.skills import CoreSettings
lazy from checks.plan.tools import Requirement


class ToolsOf(Protocol):
    @staticmethod
    def __call__(
        standards: str,
        /,
        *,
        project: str,
    ) -> Result[FrozenList[Requirement], Malformed]: ...


class Unready(Protocol):
    @staticmethod
    def __call__(standards: str, /, *, pins: Pins) -> str | None: ...


def always_ready(_standards: str, *, pins: Pins) -> None:
    _ = pins


def untaught(_standards: str) -> Teaching:
    return Teaching()


class Cores(Protocol):
    @staticmethod
    def __call__(
        root: Path,
        /,
        *,
        part: PurePosixPath,
    ) -> CoreSettings | None: ...


def coreless(_root: Path, *, part: PurePosixPath) -> None:
    _ = part


class Explore(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        targets: OrderedSequence[str],
    ) -> Effect[Command | None]: ...


def no_packages(_context: Context) -> FrozenList[str]:
    return FrozenList()


type DeclaredChecks = Callable[[Context], Effect[FrozenList[Check]]]
type ToolchainDigest = Callable[[Context], str]
type PackageFolders = Callable[[Context], Iterable[str]]
type Teach = Callable[[str], Teaching]


@final
@stateful
class Package:
    language: str
    files: Files
    tools: ToolsOf
    checks: DeclaredChecks
    toolchain: ToolchainDigest
    packages: PackageFolders = no_packages
    unready: Unready = always_ready
    command_check_scope: CommandCheckScope = WholeProject()
    teaching: Teach = untaught
    cores: Cores = coreless
    formatter: Formatter | None = None
    explore: Explore | None = None
    source: AdapterSource | None = None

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
            self.source,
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
    directories: DirectoryReads | None = None
