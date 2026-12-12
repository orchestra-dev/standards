from dataclasses import field
from enum import StrEnum, auto
from functools import partial
from pathlib import PurePosixPath
from typing import Final, TypeIs, assert_never, final
lazy from collections.abc import Callable, Hashable, Sequence

from librarian.core import settings
from librarian.core.edges import EdgeKind
from librarian.core.settings import ConfigKey, KeyPath
from librarian.core.symbols import SymbolKind
from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
lazy from librarian.core.keys import CheckName, Key, Part
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import File, RepoPath, Segment

from checks.base.exceptions import EXCEPTIONS


@final
@record
class Nearest:
    name: Segment


@final
@record
class AtRoot:
    name: Segment


type ConfigFile = Nearest | AtRoot


def nearest(name: str) -> Nearest:
    return Nearest(name=Segment(name))


def setting_path(*names: str) -> KeyPath:
    return KeyPath(
        parts=FrozenList(settings.Named(name=ConfigKey(name)) for name in names)
    )


def item_path(table: str, *, item: str) -> KeyPath:
    return KeyPath(
        parts=FrozenList((
            settings.Named(name=ConfigKey(table)),
            settings.Item(name=ConfigKey(item)),
        ))
    )


@final
@record
class Body: ...


@final
@record
class ModuleBody: ...


@final
@record
class Signatures:
    kinds: FrozenOrderedSet[EdgeKind]
    hops: int = 1


@final
@record
class Users: ...


@final
@record
class Config:
    file: ConfigFile
    under: KeyPath
    without: FrozenList[KeyPath]


@final
@record
class PathKeyed:
    file: ConfigFile
    under: KeyPath


@final
@record
class FieldKeyed:
    file: ConfigFile
    under: KeyPath
    field: ConfigKey


@final
@record
class ConfigText:
    file: ConfigFile


@final
@record
class EverySetting:
    under: KeyPath


@final
@record
class LockedImports: ...


@final
@record
class DependencyClosure: ...


@final
@record
class Presence: ...


@final
@record
class WholeTree: ...


class Base(StrEnum):
    PART = auto()
    ROOT = auto()


class Aspect(StrEnum):
    CONTENT = auto()
    PRESENCE = auto()


@final
@record
class Named:
    base: Base
    paths: FrozenList[PurePosixPath]
    aspect: Aspect = Aspect.CONTENT


@final
@record
class Checker:
    module: str
    qualname: str


def bound(function: Callable[..., object]) -> TypeIs[partial[object]]:
    return isinstance(function, partial)


def checkers_of(function: Callable[..., object] | None) -> FrozenList[Checker]:
    if function is None:
        return FrozenList()
    if not bound(function):
        return FrozenList((
            Checker(module=function.__module__, qualname=function.__qualname__),
        ))
    return FrozenList(
        checker
        for each in (function.func, *function.args, *function.keywords.values())
        if callable(each)
        for checker in checkers_of(each)
    )


@final
@record
class Companion:
    path: RepoPath
    aspect: Aspect


@final
@record
class ConfigCompanion:
    path: RepoPath
    under: KeyPath


type Found = Companion | ConfigCompanion
type Locate = Callable[[File], FrozenList[Found]]
type Finder = Callable[[], Locate]
type Wanted = Callable[[str], bool]


def every_file(_file: File, *, found: Sequence[Found]) -> FrozenList[Found]:
    return FrozenList(found)


@final
@record
class Companions:
    find: Finder


type Reading = (
    Body
    | ModuleBody
    | Signatures
    | Users
    | Config
    | PathKeyed
    | FieldKeyed
    | ConfigText
    | EverySetting
    | LockedImports
    | DependencyClosure
    | Presence
    | WholeTree
    | Named
    | Companions
)


@final
@record
class LanguageFiles: ...


@final
@record
class Matching:
    wanted: Wanted


type SubjectFiles = LanguageFiles | Matching

FUNCTIONS: Final = FrozenOrderedSet((SymbolKind.FUNCTION,))
DEFINITIONS: Final = FrozenOrderedSet((
    SymbolKind.FUNCTION,
    SymbolKind.CLASS,
    SymbolKind.CONSTANT,
))


class Grain(StrEnum):
    FILE = auto()
    SYMBOL = auto()


@final
@record
class Claims:
    grain: Grain
    readings: FrozenList[Reading]
    files: SubjectFiles = field(default_factory=LanguageFiles)


@final
@record
class TestRuns:
    files: SubjectFiles = field(default_factory=LanguageFiles)


@final
@record
class Covered:
    readings: FrozenList[Reading]
    files: SubjectFiles = field(default_factory=LanguageFiles)
    kinds: FrozenOrderedSet[SymbolKind] = field(
        default_factory=lambda: FUNCTIONS
    )


@final
@record
class Corpus:
    readings: FrozenList[Reading]


type Keying = Claims | TestRuns | Covered | Corpus

CORPUS: Final = Corpus(readings=FrozenList((WholeTree(),)))
INFERRED: Final = 2
TYPED: Final = FrozenOrderedSet((
    EdgeKind.CALL,
    EdgeKind.TYPE,
    EdgeKind.MEMBER,
    EdgeKind.IMPLEMENTS,
    EdgeKind.REF,
))
EXCEPTED: Final = FieldKeyed(
    file=nearest(EXCEPTIONS),
    under=setting_path("exception"),
    field=ConfigKey("path"),
)


@final
@record
class WholeFile:
    file: File


@final
@record
class Held:
    file: File
    symbol: Symbol


@final
@record
class TestFile:
    file: File


@final
@record
class WholePart:
    part: Part


type Subject = WholeFile | Held | TestFile | WholePart


@final
@record
class Unit[S: Hashable]:
    check: CheckName
    subject: S


@final
@record
class Keyed[S: Hashable, K: Hashable]:
    unit: Unit[S]
    key: K


@final
@record
class Recorded: ...


@final
@record
class Unrecorded: ...


type Standing = Recorded | Unrecorded


@final
@record
class Passes:
    keyed: FrozenList[Keyed[Subject, Key]]
    recorded: FrozenOrderedSet[Key]

    def standing(self, keyed: Keyed[Subject, Key]) -> Standing:
        return Recorded() if keyed.key in self.recorded else Unrecorded()


def named(subject: Subject) -> str:
    match subject:
        case WholeFile(file=file) | TestFile(file=file):
            return str(file.path)
        case Held(symbol=symbol):
            return str(symbol.id)
        case WholePart(part=part):
            return str(part.path) or "."
        case _:
            assert_never(subject)
