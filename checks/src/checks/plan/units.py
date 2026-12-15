from dataclasses import field
from typing import Final, Protocol, assert_never, final
lazy from collections.abc import Callable
lazy from pathlib import PurePosixPath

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
from std.record import record
lazy from librarian.core.keys import Key
lazy from librarian.core.outcomes import Outcome
lazy from librarian.core.probes import Scan
lazy from librarian.core.tree import RepoPath
lazy from librarian.core.units import Subject, Unit

from checks.base.exceptions import EXCEPTIONS
lazy from checks.base.values import Finding


@final
@record
class Nearest:
    name: Segment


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


type ConfigFile = Nearest | AtRoot | At | Everywhere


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


type Wanted = Callable[[str], bool]


@final
@record
class LanguageFiles: ...


@final
@record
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
@record
class PerFile:
    reach: Local | Interface = field(default_factory=Local)
    files: SubjectFiles = field(default_factory=LanguageFiles)


class ProjectDigest(Protocol):
    def __call__(self) -> Key | None: ...


@final
@record
class Projected:
    digest: ProjectDigest


@final
@record
class PerPart:
    whole: bool = False
    paths: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    reads: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    projected: Projected | None = None


class RuleFiles(Protocol):
    def __call__(self) -> FrozenOrderedDict[str, PurePosixPath]: ...


class FoundConfig(Protocol):
    def __call__(self) -> FrozenList[Config]: ...


@final
@record
class PerRule:
    rules: RuleFiles
    files: SubjectFiles = field(default_factory=LanguageFiles)


@final
@record
class PerCase:
    files: SubjectFiles = field(default_factory=LanguageFiles)


@final
@record
class PerTest:
    files: SubjectFiles = field(default_factory=LanguageFiles)


def function_kinds() -> FrozenOrderedSet[SymbolKind]:
    return FUNCTIONS


@final
@record
class PerMutant:
    by: str
    files: SubjectFiles = field(default_factory=LanguageFiles)
    kinds: FrozenOrderedSet[SymbolKind] = field(
        default_factory=function_kinds,
    )


type Grain = PerFile | PerPart | PerRule | PerCase | PerTest | PerMutant


@final
@record
class Units:
    grain: Grain = field(default_factory=PerPart)
    config: FrozenList[Config] = field(default_factory=FrozenList)
    tool: str | None = None
    found: FoundConfig | None = None
    configs: FrozenOrderedSet[Segment] = NO_NAMES
    scans: FrozenList[Scan] = NO_SCANS


PART: Final = Units()
WHOLE: Final = Units(grain=PerPart(whole=True))
EXCEPTED: Final = nearest(EXCEPTIONS, "exception")


@final
@record
class Keyed:
    scope: str
    keys: FrozenOrderedDict[Unit, Key]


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


def named(subject: Subject) -> str:
    match subject:
        case InFile(file=file) | NamedTest(file=file):
            return str(file.path)
        case InPart(part=part):
            return str(part.path) or "."
        case Whole():
            return "."
        case Mutant(symbol=symbol):
            return str(symbol.id)
        case TestCase(test=test, case=case):
            return f"{test.id}[{case}]" if case is not None else str(test.id)
        case _:
            assert_never(subject)
