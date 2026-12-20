from dataclasses import field
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, Never, Protocol, assert_never, final, override
lazy from collections.abc import Callable, Iterable

from librarian.core import settings
from librarian.core.outcomes import Failed, Passed
from librarian.core.probes import NO_NAMES, NO_SCANS
from librarian.core.settings import ROOT_KEY, ConfigKey, KeyPath
from librarian.core.symbols import SymbolKind
from librarian.core.tree import Segment
from librarian.core.units import (
    InFile,
    InPart,
    Interface,
    Local,
    Mutant,
    NamedTest,
    TestCase,
    Whole,
)
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record, stateful
lazy from librarian.core.keys import Key
lazy from librarian.core.outcomes import Outcome
lazy from librarian.core.probes import Scan
lazy from librarian.core.tree import RepoPath
lazy from librarian.core.units import Subject, Unit
lazy from std.collections import OrderedMapping
lazy from std.effect import Effect, Scope

from checks.base.exceptions import EXCEPTIONS
from checks.base.values import ScopeName
lazy from checks.base.values import Finding


@final
@record
class Nearest:
    name: Segment


@final
@record
class AncestorConfig:
    marker: Segment
    names: FrozenList[Segment]


@final
@record
class AtRoot:
    name: Segment


@final
@record
class At:
    path: RepoPath


@final
@record
class Everywhere: ...


type ConfigFile = Nearest | AncestorConfig | AtRoot | At | Everywhere


@final
@record
class Config:
    file: ConfigFile
    under: KeyPath = ROOT_KEY


def setting_path(*names: str) -> KeyPath:
    return KeyPath(
        parts=FrozenList(
            settings.Named(name=ConfigKey(name)) for name in names
        ),
    )


def item_path(table: str, *, item: str) -> KeyPath:
    return KeyPath(
        parts=FrozenList((
            settings.Named(name=ConfigKey(table)),
            settings.Item(name=ConfigKey(item)),
        )),
    )


def nearest(name: str, *names: str) -> Config:
    return Config(file=Nearest(name=Segment(name)), under=setting_path(*names))


def at_root(name: str, *names: str) -> Config:
    return Config(file=AtRoot(name=Segment(name)), under=setting_path(*names))


def config_names(*names: str) -> FrozenOrderedSet[Segment]:
    return FrozenOrderedSet(map(Segment, names))


type Wanted = Callable[[PurePosixPath], bool]


@final
@record
class LanguageFiles: ...


@final
@stateful
class Matching:
    wanted: Wanted


type SubjectFiles = LanguageFiles | Matching

FUNCTIONS: Final = FrozenOrderedSet[SymbolKind]((SymbolKind.FUNCTION,))
DEFINITIONS: Final = FrozenOrderedSet[SymbolKind]((
    SymbolKind.FUNCTION,
    SymbolKind.CLASS,
    SymbolKind.CONSTANT,
))


@final
@stateful
class PerFile:
    reach: Local | Interface = field(default_factory=Local)
    files: SubjectFiles = field(default_factory=LanguageFiles)


class PartScope(Enum):
    PART = auto()
    WHOLE = auto()


class ProjectDigest(Protocol):
    def __call__(self) -> Effect[Key | None, Never, Scope]: ...


@final
@stateful
class ProjectedPart:
    scope: PartScope
    digest: ProjectDigest


@final
@record
class PerPart:
    scope: PartScope = PartScope.PART
    paths: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    reads: FrozenList[PurePosixPath] = field(default_factory=FrozenList)


class RuleFiles(Protocol):
    def __call__(self) -> OrderedMapping[str, PurePosixPath]: ...


class FoundConfig(Protocol):
    def __call__(self) -> Effect[Iterable[Config]]: ...


@final
@stateful
class PerRule:
    rules: RuleFiles
    arguments: FrozenOrderedDict[str, FrozenList[str]] = field(
        default_factory=FrozenOrderedDict
    )
    files: SubjectFiles = field(default_factory=LanguageFiles)


@final
@stateful
class PerCase:
    files: SubjectFiles = field(default_factory=LanguageFiles)


@final
@stateful
class PerTest:
    files: SubjectFiles = field(default_factory=LanguageFiles)


def function_kinds() -> FrozenOrderedSet[SymbolKind]:
    return FUNCTIONS


@final
@stateful
class PerMutant:
    by: str
    files: SubjectFiles = field(default_factory=LanguageFiles)
    kinds: FrozenOrderedSet[SymbolKind] = field(
        default_factory=function_kinds,
    )


type Grain = (
    PerFile | PerPart | ProjectedPart | PerRule | PerCase | PerTest | PerMutant
)


@final
@stateful
class Units:
    grain: Grain = field(default_factory=PerPart)
    config: FrozenList[Config] = field(default_factory=FrozenList)
    file_config: FrozenList[Config] = field(default_factory=FrozenList)
    support: FrozenOrderedSet[PurePosixPath] = FrozenOrderedSet[PurePosixPath]()
    tool: str | None = None
    found: FoundConfig | None = None
    configs: FrozenOrderedSet[Segment] = NO_NAMES
    scans: FrozenList[Scan] = NO_SCANS

    def _bindings(self) -> FrozenList[object]:
        return FrozenList((
            self.grain,
            self.config,
            self.file_config,
            self.support,
            self.tool,
            self.found,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Units):
            return self._bindings() == other._bindings()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._bindings())


PART: Final = Units()
WHOLE: Final = Units(grain=PerPart(scope=PartScope.WHOLE))
EXCEPTED: Final = nearest(EXCEPTIONS.name, "exception")


@final
@record
class Keyed:
    scope: ScopeName
    keys: FrozenOrderedDict[Unit, Key]
    fingerprints: FrozenOrderedDict[Unit, Key] = field(
        default_factory=FrozenOrderedDict
    )
    units: FrozenList[Unit] = field(default_factory=FrozenList)


@final
@record
class Standing:
    keyed: Keyed
    outcome: Outcome | None
    findings: FrozenList[Finding] = field(default_factory=FrozenList)

    @property
    def passed(self) -> bool:
        return isinstance(self.outcome, Passed)

    @property
    def failed(self) -> Failed | None:
        return self.outcome if isinstance(self.outcome, Failed) else None


def named(subject: Subject) -> ScopeName:
    match subject:
        case InFile(file=file) | NamedTest(file=file):
            return ScopeName(str(file.path))
        case InPart(part=part):
            return ScopeName(str(part.path) or ".")
        case Whole():
            return ScopeName(".")
        case Mutant(symbol=symbol):
            return ScopeName(str(symbol.id))
        case TestCase(test=test, case=case):
            return ScopeName(
                f"{test.id}[{case}]" if case is not None else str(test.id)
            )
        case _:
            assert_never(subject)
