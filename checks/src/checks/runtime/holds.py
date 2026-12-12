from dataclasses import field
from functools import partial
from pathlib import PurePosixPath
from typing import Final, Protocol, assert_never, final
lazy from collections.abc import Callable, Iterable, Mapping, Sequence
lazy from pathlib import Path

from librarian.core import selection
from librarian.core.holds import Aspect, CheckRun, Claimed, Read
from librarian.core.keys import CheckName, Part, Scope, Tool, Version
from librarian.core.selection import (
    ByField,
    ByPath,
    Closure,
    Dependencies,
    Exactly,
    Locked,
    Minus,
    One,
    Settings,
    Under,
    Union,
    UnknownName,
    UsedBy,
    Uses,
)
from librarian.core.symbols import QualName, TopLevel, parse_qualname
from librarian.core.tree import (
    DEPENDENCIES,
    ROOT,
    SEPARATOR,
    Directory,
    File,
    RepoPath,
    Role,
    Untracked,
    parse_path,
)
from librarian.shell.interfaces.library import Keys
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from librarian.core.edges import EdgeKind
lazy from librarian.core.keys import Key, KeySession
lazy from librarian.core.packages import DuplicatePackage
lazy from librarian.core.selection import Defines, Selection
lazy from librarian.core.settings import KeyPath
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import FileTree, InvalidPath

from checks.plan import attribution, reads
from checks.plan.reads import (
    AtRoot,
    Base,
    Body,
    Checker,
    Claims,
    Companions,
    Config,
    ConfigCompanion,
    ConfigText,
    Corpus,
    Covered,
    DependencyClosure,
    EverySetting,
    FieldKeyed,
    Grain,
    Held,
    Keyed,
    LockedImports,
    ModuleBody,
    Named,
    PathKeyed,
    Presence,
    Signatures,
    TestFile,
    TestRuns,
    Unit,
    Users,
    WholeFile,
    WholePart,
    WholeTree,
)
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.sides import Side
lazy from checks.plan.attribution import Owner
lazy from checks.plan.reads import (
    ConfigFile,
    Found,
    Keying,
    Locate,
    Reading,
    Subject,
)

UNTRACKED_NAMED: Final = (
    "is no folder or file Git tracks; fix: name a tracked folder or file"
    " by its path from"
)


class Library(Protocol):
    @property
    def tree(self) -> FileTree: ...

    @property
    def all_symbols(self) -> Defines: ...

    def symbols_in(self, file: File) -> FrozenList[Symbol] | Untracked: ...

    def owner(self, file: File, *, line: int) -> Symbol | Untracked: ...

    def keys(
        self, claims: Iterable[Claimed]
    ) -> Mapping[Claimed, Key | UnknownName]: ...

    def test_key(self, run: CheckRun, *, test: File) -> Key: ...


@final
@record
class NoLibrarian:
    project: Path


@final
@record
class Opened:
    keys: Keys
    part: Part


def opened(
    project: Path, *, root: Path
) -> Opened | NoLibrarian | InvalidPath | DuplicatePackage:
    match Keys.at(project):
        case None:
            return NoLibrarian(project=project)
        case Keys() as found:
            return opened_at(found, project=project, root=root)
        case failed:
            return failed


def opened_at(keys: Keys, *, project: Path, root: Path) -> Opened | InvalidPath:
    match part_at(project, root=root):
        case Part() as part:
            return Opened(keys=keys, part=part)
        case invalid:
            return invalid


def file_of(subject: Subject) -> File | None:
    match subject:
        case WholeFile(file=file) | Held(file=file) | TestFile(file=file):
            return file
        case _:
            return None


def path_of(subject: Subject) -> RepoPath:
    match subject:
        case WholeFile(file=file) | Held(file=file) | TestFile(file=file):
            return file.path
        case WholePart(part=part):
            return part.path
        case _:
            assert_never(subject)


TOOLCHAIN: Final = Tool("toolchain")


def pins_of(
    tools: Sequence[str], *, pins: Pins, toolchain: str | None
) -> FrozenOrderedDict[Tool, Version]:
    return FrozenOrderedDict({
        **{
            Tool(tool): Version(version)
            for tool, version in pins.versions().items()
            if tool in tools
        },
        **({} if toolchain is None else {TOOLCHAIN: Version(toolchain)}),
    })


def run_of(
    check: str,
    *,
    subject: Subject,
    part: Part | None,
    pins: Mapping[Tool, Version],
) -> CheckRun:
    return CheckRun(
        check=CheckName(check),
        scope=Scope(path=path_of(subject), part=part),
        pins=FrozenOrderedDict(pins),
    )


def symbols_of(keys: Library, *, file: File) -> FrozenList[Symbol]:
    match keys.symbols_in(file):
        case Untracked():
            return FrozenList()
        case found:
            return found


def claimed(
    grain: Grain, *, keys: Library, files: Sequence[File]
) -> FrozenList[Subject]:
    if grain is Grain.FILE:
        return FrozenList(WholeFile(file=file) for file in files)
    return FrozenList(
        Held(file=file, symbol=symbol)
        for file in files
        for symbol in symbols_of(keys, file=file)
    )


def subjects_of(
    keying: Keying, *, keys: Library, files: Sequence[File], part: Part
) -> FrozenList[Subject]:
    match keying:
        case Claims(grain=grain):
            return claimed(grain, keys=keys, files=files)
        case Covered():
            return FrozenList(
                Held(file=file, symbol=symbol)
                for file in files
                for symbol in symbols_of(keys, file=file)
                if not isinstance(symbol, TopLevel)
            )
        case TestRuns():
            return FrozenList(TestFile(file=file) for file in files)
        case _:
            return FrozenList((WholePart(part=part),))


MOUNTED: Final = RepoPath(parts=FrozenList((DEPENDENCIES,)))


def repository_under(directory: Directory, *, tree: FileTree) -> Selection:
    whole = Under(directory=directory)
    match tree.directory(MOUNTED):
        case Directory() as mounted if directory == tree.root:
            return Minus(base=whole, without=Under(directory=mounted))
        case _:
            return whole


def under(part: Part, *, tree: FileTree) -> Selection:
    match tree.directory(part.path):
        case Directory() as directory:
            return repository_under(directory, tree=tree)
        case _:
            return Union(parts=FrozenList())


def placed(subject: Subject, *, tree: FileTree) -> Selection:
    match subject:
        case WholeFile(file=file) | Held(file=file) | TestFile(file=file):
            return Exactly(file=file)
        case WholePart(part=part):
            return under(part, tree=tree)
        case _:
            assert_never(subject)


def selected(subject: Subject, *, tree: FileTree) -> Selection:
    match subject:
        case Held(symbol=symbol):
            return One(symbol=symbol)
        case _:
            return placed(subject, tree=tree)


def folders(subject: Subject) -> FrozenList[RepoPath]:
    parts = path_of(subject).parts
    depth = len(parts) - (0 if isinstance(subject, WholePart) else 1)
    return FrozenList(
        RepoPath(parts=FrozenList(parts[:level]))
        for level in range(depth, -1, -1)
    )


def tracked(tree: FileTree, *, path: RepoPath) -> File | None:
    match tree.file(path):
        case File() as found:
            return found
        case _:
            return None


def config_of(
    config: ConfigFile, *, subject: Subject, tree: FileTree
) -> File | None:
    match config:
        case AtRoot(name=name):
            return tracked(tree, path=RepoPath(parts=FrozenList((name,))))
        case _:
            return next(
                (
                    found
                    for folder in folders(subject)
                    if (found := tracked(tree, path=folder.child(config.name)))
                    is not None
                ),
                None,
            )


def settings_at(file: File, *, under: KeyPath) -> Settings:
    return Settings(of=Exactly(file=file), under=under)


def configured(
    reading: Config | PathKeyed | FieldKeyed | ConfigText,
    *,
    file: File,
    place: Selection,
) -> Selection:
    match reading:
        case ConfigText():
            return Exactly(file=file)
        case PathKeyed(under=under):
            return ByPath(of=settings_at(file, under=under), files=place)
        case FieldKeyed(under=under, field=field):
            return ByField(
                of=settings_at(file, under=under), field=field, files=place
            )
        case Config(under=under, without=[]):
            return settings_at(file, under=under)
        case Config(under=under, without=without):
            return Minus(
                base=settings_at(file, under=under),
                without=Union(
                    parts=FrozenList(
                        settings_at(file, under=each) for each in without
                    )
                ),
            )
        case _:
            assert_never(reading)


def config_reads(
    reading: Config | PathKeyed | FieldKeyed | ConfigText,
    *,
    subject: Subject,
    keys: Library,
) -> FrozenList[Read]:
    place = placed(subject, tree=keys.tree)
    return FrozenList(
        Read(
            selection=configured(reading, file=file, place=place),
            aspect=Aspect.BODY,
        )
        for file in (config_of(reading.file, subject=subject, tree=keys.tree),)
        if file is not None
    )


def module_reads(subject: Subject, *, keys: Library) -> FrozenList[Read]:
    match file_of(subject):
        case File() as file:
            return FrozenList(
                Read(selection=One(symbol=symbol), aspect=Aspect.BODY)
                for symbol in symbols_of(keys, file=file)
                if isinstance(symbol, TopLevel)
            )
        case _:
            return FrozenList()


def aspect_of(aspect: reads.Aspect) -> Aspect:
    match aspect:
        case reads.Aspect.CONTENT:
            return Aspect.BODY
        case _:
            return Aspect.PRESENCE


def selection_at(tree: FileTree, *, path: RepoPath) -> Selection | None:
    match tree.nodes.get(path):
        case Directory() as directory:
            return Under(directory=directory)
        case File() as file:
            return Exactly(file=file)
        case _:
            return None


def companion_read(found: Found, *, tree: FileTree) -> Read | None:
    match found, tree.nodes.get(found.path):
        case ConfigCompanion(under=under), File() as file:
            return Read(
                selection=settings_at(file, under=under), aspect=Aspect.BODY
            )
        case reads.Companion(aspect=aspect), File() as file:
            return Read(selection=Exactly(file=file), aspect=aspect_of(aspect))
        case reads.Companion(aspect=aspect), Directory() as directory:
            return Read(
                selection=Under(directory=directory), aspect=aspect_of(aspect)
            )
        case _:
            return None


def companion_reads(
    found: Sequence[Found], *, tree: FileTree
) -> FrozenList[Read]:
    return FrozenList(
        read
        for each in found
        if (read := companion_read(each, tree=tree)) is not None
    )


def base_name(base: Base) -> str:
    match base:
        case Base.PART:
            return "the part's folder"
        case Base.ROOT:
            return "the repository root"
        case _:
            assert_never(base)


def base_of(base: Base, *, subject: Subject) -> RepoPath:
    match base, subject:
        case Base.PART, WholePart(part=part):
            return part.path
        case _:
            return ROOT


def joined(base: RepoPath, *, path: PurePosixPath) -> RepoPath | None:
    match parse_path(SEPARATOR.join((*base.parts, *path.parts))):
        case RepoPath() as found:
            return found
        case _:
            return None


def named_at(
    tree: FileTree, *, base: RepoPath, path: PurePosixPath
) -> Selection | None:
    match joined(base, path=path):
        case RepoPath() as at:
            return selection_at(tree, path=at)
        case _:
            return None


def named_reads(
    reading: Named, *, subject: Subject, tree: FileTree
) -> FrozenList[Read]:
    base = base_of(reading.base, subject=subject)
    return FrozenList(
        Read(selection=found, aspect=aspect_of(reading.aspect))
        for path in reading.paths
        if (found := named_at(tree, base=base, path=path)) is not None
    )


def untracked_named(
    keying: Keying, *, check: str, tree: FileTree, part: Part
) -> FrozenList[str]:
    match keying:
        case (
            Claims(readings=readings)
            | Covered(readings=readings)
            | Corpus(readings=readings)
        ):
            pass
        case _:
            return FrozenList()
    subject = WholePart(part=part)
    return FrozenList(
        f"{check}: `{path}` {UNTRACKED_NAMED} {base_name(reading.base)}"
        for reading in readings
        if isinstance(reading, Named)
        for path in reading.paths
        if named_at(
            tree, base=base_of(reading.base, subject=subject), path=path
        )
        is None
    )


def located(
    keying: Keying, *, subject: Subject, locates: Sequence[Locate]
) -> FrozenList[Found]:
    match keying, file_of(subject):
        case Claims() | Covered() | Corpus(), File() as file:
            return FrozenList(
                found for locate in locates for found in locate(file)
            )
        case _:
            return FrozenList()


def locates_of(keying: Keying) -> FrozenList[Locate]:
    match keying:
        case (
            Claims(readings=readings)
            | Covered(readings=readings)
            | Corpus(readings=readings)
        ):
            return FrozenList(
                reading.find()
                for reading in readings
                if isinstance(reading, Companions)
            )
        case _:
            return FrozenList()


def uses_within(
    own: Selection,
    *,
    within: Selection,
    kinds: FrozenOrderedSet[EdgeKind],
    hops: int,
) -> Selection:
    used = Uses(of=own, within=within, kinds=kinds)
    if hops <= 1:
        return used
    further = uses_within(used, within=within, kinds=kinds, hops=hops - 1)
    return Union(parts=FrozenList((used, further)))


def related_read(
    reading: Body | Signatures | Users | LockedImports | Presence,
    *,
    own: Selection,
    keys: Library,
) -> Read:
    match reading:
        case Body():
            return Read(selection=own, aspect=Aspect.BODY)
        case Signatures(kinds=kinds, hops=hops):
            used = uses_within(
                own, within=keys.all_symbols, kinds=kinds, hops=hops
            )
            return Read(selection=used, aspect=Aspect.SIGNATURE)
        case Users():
            users = UsedBy(of=own, within=keys.all_symbols)
            return Read(selection=users, aspect=Aspect.PRESENCE)
        case LockedImports():
            return Read(selection=Locked(of=own), aspect=Aspect.BODY)
        case Presence():
            return Read(selection=own, aspect=Aspect.PRESENCE)
        case _:
            assert_never(reading)


def wide_read(
    reading: WholeTree | EverySetting | DependencyClosure,
    *,
    subject: Subject,
    tree: FileTree,
) -> Read:
    whole = repository_under(tree.root, tree=tree)
    match reading:
        case WholeTree():
            return Read(selection=whole, aspect=Aspect.BODY)
        case EverySetting(under=under):
            every = Settings(of=whole, under=under)
            return Read(selection=every, aspect=Aspect.BODY)
        case DependencyClosure():
            depended = Dependencies(of=placed(subject, tree=tree))
            return Read(selection=Closure(step=depended), aspect=Aspect.BODY)
        case _:
            assert_never(reading)


def reading_reads(
    reading: Reading, *, subject: Subject, keys: Library
) -> FrozenList[Read]:
    match reading:
        case Body() | Signatures() | Users() | LockedImports() | Presence():
            own = selected(subject, tree=keys.tree)
            return FrozenList((related_read(reading, own=own, keys=keys),))
        case WholeTree() | EverySetting() | DependencyClosure():
            wide = wide_read(reading, subject=subject, tree=keys.tree)
            return FrozenList((wide,))
        case ModuleBody():
            return module_reads(subject, keys=keys)
        case Config() | PathKeyed() | FieldKeyed() | ConfigText():
            return config_reads(reading, subject=subject, keys=keys)
        case Named():
            return named_reads(reading, subject=subject, tree=keys.tree)
        case Companions():
            return FrozenList()
        case _:
            assert_never(reading)


def reads_of(
    keying: Claims | Covered | Corpus,
    *,
    subject: Subject,
    keys: Library,
    found: Sequence[Found] = (),
) -> FrozenList[Read]:
    return FrozenList((
        *(
            read
            for reading in keying.readings
            for read in reading_reads(reading, subject=subject, keys=keys)
        ),
        *companion_reads(found, tree=keys.tree),
    ))


def defined(checker: Checker) -> Selection:
    match parse_qualname(checker.qualname):
        case QualName() as qualname:
            return selection.Named(module=checker.module, qualname=qualname)
        case _:
            return Union(parts=FrozenList())


def checker_read(checkers: Sequence[Checker], *, tree: FileTree) -> Read:
    named = FrozenList(defined(checker) for checker in checkers)
    uses = Uses(of=Union(parts=named), within=selection.all_symbols(tree))
    return Read(
        selection=Union(parts=FrozenList((*named, Closure(step=uses)))),
        aspect=Aspect.BODY,
    )


@final
@record
class Claiming:
    check: str
    keying: Keying
    checkers: FrozenList[Checker]
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    toolchain: bool = False
    side: Side | None = None


@final
@record
class Claim:
    keying: Keying
    subject: Subject
    run: CheckRun
    checkers: FrozenList[Checker]
    found: FrozenList[Found] = field(default_factory=FrozenList)


def claimed_of(claim: Claim, *, keys: Library) -> Claimed | Key:
    match claim.keying, claim.subject:
        case TestRuns(), TestFile(file=file):
            return keys.test_key(claim.run, test=file)
        case (Claims() | Covered() | Corpus()) as declared, subject:
            return Claimed(
                run=claim.run,
                reads=FrozenList((
                    *reads_of(
                        declared, subject=subject, keys=keys, found=claim.found
                    ),
                    checker_read(claim.checkers, tree=keys.tree),
                )),
            )
        case _:
            return Claimed(run=claim.run, reads=FrozenList())


@final
@record
class Asked:
    claim: Claim
    asked: Claimed | Key


@final
@record
class Batch:
    keyed: FrozenList[Keyed[Subject, Key]]
    unknown: FrozenOrderedSet[str]


def key_in(
    found: Mapping[Claimed, Key | UnknownName], *, asked: Claimed | Key
) -> Key | UnknownName | None:
    match asked:
        case Claimed():
            return found.get(asked)
        case key:
            return key


def unknown_line(check: CheckName, *, unknown: UnknownName) -> str:
    return (
        f"{check}: {unknown}, so the check's units have no key; fix: declare"
        " the function the check runs now as its checker"
    )


def keyed(claims: Sequence[Claim], *, keys: Library) -> Batch:
    asked = FrozenList(
        Asked(claim=claim, asked=claimed_of(claim, keys=keys))
        for claim in claims
    )
    found = keys.keys(
        each.asked for each in asked if isinstance(each.asked, Claimed)
    )
    looked = FrozenList(
        (each.claim, key_in(found, asked=each.asked)) for each in asked
    )
    return Batch(
        keyed=FrozenList(
            Keyed(
                unit=Unit(check=claim.run.check, subject=claim.subject), key=key
            )
            for claim, key in looked
            if key is not None and not isinstance(key, UnknownName)
        ),
        unknown=FrozenOrderedSet(
            unknown_line(claim.run.check, unknown=key)
            for claim, key in looked
            if isinstance(key, UnknownName)
        ),
    )


def touched_by(
    read: Read, *, session: KeySession
) -> FrozenOrderedSet[RepoPath]:
    nodes = selection.select(
        read.selection, tree=session.tree, graph=session.graph
    )
    return FrozenOrderedSet((
        *(file.path for file in selection.files_of(nodes)),
        *(symbol.id.path for symbol in selection.symbols_of(nodes)),
        *(setting.file.path for setting in selection.settings_of(nodes)),
    ))


def held_at(
    keys: Library, *, file: File, line: int
) -> FrozenList[Subject] | attribution.Untracked:
    match keys.owner(file, line=line):
        case Untracked():
            return attribution.Untracked()
        case symbol:
            return FrozenList((Held(file=file, symbol=symbol),))


def owned(
    keys: Library, *, file: File, grain: Grain, line: int | None
) -> FrozenList[Subject] | attribution.Untracked:
    match grain, line:
        case Grain.FILE, _:
            return FrozenList((WholeFile(file=file),))
        case _, int() as at:
            return held_at(keys, file=file, line=at)
        case _:
            return FrozenList(
                Held(file=file, symbol=symbol)
                for symbol in symbols_of(keys, file=file)
            )


def owned_at(
    path: PurePosixPath, /, *, keys: Library, grain: Grain, line: int | None
) -> FrozenList[Subject] | attribution.Untracked:
    match parse_path(str(path)):
        case RepoPath() as parsed if (
            file := tracked(keys.tree, path=parsed)
        ) is not None:
            return owned(keys, file=file, grain=grain, line=line)
        case _:
            return attribution.Untracked()


def owner_in(keys: Library, *, grain: Grain) -> Owner[Subject]:
    return partial(owned_at, keys=keys, grain=grain)


def tested_at(
    path: PurePosixPath, /, *, keys: Library, line: int | None
) -> FrozenList[Subject] | attribution.Untracked:
    match owned_at(path, keys=keys, grain=Grain.FILE, line=line):
        case attribution.Untracked() as untracked:
            return untracked
        case found:
            return FrozenList(
                TestFile(file=file)
                for each in found
                if (file := file_of(each)) is not None
            )


def tester_in(keys: Library) -> Owner[Subject]:
    return partial(tested_at, keys=keys)


def test_paths(subjects: Iterable[Subject], *, part: Part) -> FrozenList[str]:
    depth = len(part.path.parts)
    return FrozenList(
        SEPARATOR.join(subject.file.path.parts[depth:])
        for subject in subjects
        if isinstance(subject, TestFile)
    )


def repo_path(path: Path, *, root: Path) -> RepoPath | None:
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        return None
    match parse_path(resolved.relative_to(root).as_posix()):
        case RepoPath() as found:
            return found
        case _:
            return None


def part_at(project: Path, *, root: Path) -> Part | InvalidPath:
    inside = project.resolve().relative_to(root.resolve()).parts
    if not inside:
        return Part(path=RepoPath(parts=FrozenList()))
    match parse_path(SEPARATOR.join(inside)):
        case RepoPath() as path:
            return Part(path=path)
        case invalid:
            return invalid


def wanted_in(
    path: RepoPath, *, part: Part, wanted: Callable[[str], bool]
) -> bool:
    depth = len(part.path.parts)
    return path.parts[:depth] == part.path.parts and wanted(
        SEPARATOR.join(path.parts[depth:])
    )


def files_in(
    tree: FileTree, *, part: Part, wanted: Callable[[str], bool]
) -> FrozenList[File]:
    return FrozenList(
        node
        for path, node in tree.nodes.items()
        if isinstance(node, File)
        and node.role is not Role.DEPENDENCY
        and wanted_in(path, part=part, wanted=wanted)
    )


def claims_of(
    claiming: Claiming,
    *,
    library: Opened,
    files: Sequence[File],
    pins: Mapping[Tool, Version],
) -> FrozenList[Claim]:
    keying = claiming.keying
    part = library.part
    locates = locates_of(keying)
    return FrozenList(
        Claim(
            keying=keying,
            subject=subject,
            run=run_of(claiming.check, subject=subject, part=part, pins=pins),
            checkers=claiming.checkers,
            found=located(keying, subject=subject, locates=locates),
        )
        for subject in subjects_of(
            keying, keys=library.keys, files=files, part=part
        )
    )


def refreshed(found: Opened) -> Opened | InvalidPath | DuplicatePackage:
    match found.keys.refreshed():
        case Keys() as keys:
            return Opened(keys=keys, part=found.part)
        case failed:
            return failed


def warmed(folder: Path) -> None:
    _ = Keys.at(folder)
