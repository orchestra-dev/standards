from dataclasses import field, replace
from functools import partial
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Final, Protocol, assert_never, final
lazy from collections.abc import Callable, Iterable, Mapping, Sequence
lazy from pathlib import Path

from librarian.core import recordings, selection
from librarian.core.digests import Digest
from librarian.core.holds import Aspect, CheckRun, Claimed, Read
from librarian.core.keys import CheckName, InputName, Part, Scope, Tool, Version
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
from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    Function,
    QualName,
    TopLevel,
    kind_of,
    parse_qualname,
)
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
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
    grouped,
)
from std.record import record
lazy from librarian.core.edges import EdgeKind
lazy from librarian.core.keys import Key, KeySession
lazy from librarian.core.packages import DuplicatePackage
lazy from librarian.core.recordings import Coverages
lazy from librarian.core.selection import Defines, Selection
lazy from librarian.core.settings import KeyPath
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import FileTree, InvalidPath

from checks.plan import attribution, declaration, reads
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

READINGS: Final = InputName("readings")
CHECKER: Final = InputName("checker")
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

    def coverages(self, subjects: Iterable[Symbol]) -> Coverages: ...

    def covered_keys(
        self, run: CheckRun, *, coverages: Coverages
    ) -> FrozenOrderedDict[Symbol, Key]: ...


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
        **(
            FrozenOrderedDict({TOOLCHAIN: Version(toolchain)})
            if toolchain is not None
            else FrozenOrderedDict()
        ),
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


def own_source(file: File) -> bool:
    return file.role is Role.SOURCE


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
        case Covered(kinds=kinds):
            return FrozenList(
                Held(file=file, symbol=symbol)
                for file in files
                if own_source(file)
                for symbol in symbols_of(keys, file=file)
                if kind_of(symbol) in kinds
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


def shipped_path(path: str, *, root: Path) -> PurePosixPath | None:
    found = Path(path).resolve()
    inside = root.resolve()
    if not found.is_relative_to(inside):
        return None
    return PurePosixPath(found.relative_to(inside).as_posix())


def shipped_paths(
    paths: Sequence[str], *, root: Path | None
) -> FrozenList[PurePosixPath]:
    if root is None:
        return FrozenList()
    return FrozenList(
        each
        for path in paths
        if (each := shipped_path(path, root=root)) is not None
    )


def shipped_reads(
    paths: Sequence[PurePosixPath], *, tree: FileTree
) -> FrozenList[Read]:
    return FrozenList(
        Read(selection=found, aspect=Aspect.BODY)
        for path in paths
        if (found := named_at(tree, base=ROOT, path=path)) is not None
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
    own: Selection, *, within: Selection, kinds: OrderedSet[EdgeKind], hops: int
) -> Selection:
    used = Uses(of=own, within=within, kinds=FrozenOrderedSet(kinds))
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
class InTree: ...


@final
@record
class Outside:
    commit: str
    shipped: FrozenOrderedDict[str, Digest]


type Place = InTree | Outside


def files_under(path: Path) -> FrozenList[Path]:
    if path.is_dir():
        return FrozenList(
            sorted(each for each in path.rglob("*") if each.is_file())
        )
    return FrozenList((path,) if path.is_file() else ())


def shipped_digests(
    paths: Sequence[str], *, home: Path
) -> FrozenOrderedDict[str, Digest]:
    inside = home.resolve()
    return FrozenOrderedDict(
        (
            file.relative_to(inside).as_posix(),
            Digest(sha256(file.read_bytes()).hexdigest()),
        )
        for path in paths
        for file in files_under(Path(path).resolve())
        if file.is_relative_to(inside)
    )


def outside_digest(outside: Outside) -> Digest:
    lines = (
        outside.commit,
        *(f"{path} {digest}" for path, digest in outside.shipped.items()),
    )
    return Digest(sha256("\n".join(lines).encode()).hexdigest())


@final
@record
class Claiming:
    check: str
    keying: Keying
    checkers: FrozenList[Checker]
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    toolchain: bool = False
    shipped: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    side: Side | None = None
    place: Place = field(default_factory=InTree)


@final
@record
class Claim:
    keying: Keying
    subject: Subject
    run: CheckRun
    checkers: FrozenList[Checker]
    found: FrozenList[Found] = field(default_factory=FrozenList)
    shipped: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    place: Place = field(default_factory=InTree)


def claimed_of(claim: Claim, *, keys: Library) -> Claimed:
    match claim.keying:
        case Claims() | Covered() | Corpus() as declared:
            declared_reads = reads_of(
                declared, subject=claim.subject, keys=keys, found=claim.found
            )
        case TestRuns():
            declared_reads = FrozenList()
        case _:
            assert_never(claim.keying)
    match claim.place:
        case InTree():
            return Claimed(
                run=claim.run,
                reads=FrozenList((
                    *declared_reads,
                    *shipped_reads(claim.shipped, tree=keys.tree),
                    checker_read(claim.checkers, tree=keys.tree),
                )),
            )
        case Outside() as outside:
            return Claimed(
                run=replace(
                    claim.run,
                    inputs=FrozenOrderedDict({
                        CHECKER: outside_digest(outside)
                    }),
                ),
                reads=declared_reads,
            )
        case _:
            assert_never(claim.place)


@final
@record
class Batch:
    keyed: FrozenList[Keyed[Subject, Key]]
    unknown: FrozenOrderedSet[str]


def merged(batches: Iterable[Batch]) -> Batch:
    found = FrozenList(batches)
    return Batch(
        keyed=FrozenList(each for batch in found for each in batch.keyed),
        unknown=FrozenOrderedSet(
            line for batch in found for line in batch.unknown
        ),
    )


def unknown_line(check: CheckName, *, unknown: UnknownName) -> str:
    return (
        f"{check}: {unknown}, so the check's units have no key; fix: declare"
        " the function the check runs now as its checker"
    )


def keyed(claims: Sequence[Claim], *, keys: Library) -> Batch:
    batches = (
        claimed_keyed(
            FrozenList(
                claim
                for claim in claims
                if isinstance(claim.keying, Claims | Corpus)
            ),
            keys=keys,
        ),
        tested_keyed(
            FrozenList(
                claim for claim in claims if isinstance(claim.keying, TestRuns)
            ),
            keys=keys,
        ),
        covered_keyed(
            FrozenList(
                claim for claim in claims if isinstance(claim.keying, Covered)
            ),
            keys=keys,
        ),
    )
    return merged(batches)


def looked_up(
    claims: Sequence[Claim], *, keys: Library
) -> FrozenList[tuple[Claim, Key | UnknownName]]:
    asked = FrozenList(
        (claim, claimed_of(claim, keys=keys)) for claim in claims
    )
    found = keys.keys(claimed for _, claimed in asked)
    return FrozenList(
        (claim, key)
        for claim, claimed in asked
        if (key := found.get(claimed)) is not None
    )


def unknown_of(
    looked: Iterable[tuple[Claim, Key | UnknownName]],
) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        unknown_line(claim.run.check, unknown=key)
        for claim, key in looked
        if isinstance(key, UnknownName)
    )


def claimed_keyed(claims: Sequence[Claim], *, keys: Library) -> Batch:
    looked = looked_up(claims, keys=keys)
    return Batch(
        keyed=FrozenList(
            Keyed(
                unit=Unit(check=claim.run.check, subject=claim.subject), key=key
            )
            for claim, key in looked
            if not isinstance(key, UnknownName)
        ),
        unknown=unknown_of(looked),
    )


def with_input(run: CheckRun, *, name: InputName, key: Key) -> CheckRun:
    return replace(run, inputs=FrozenOrderedDict({name: Digest(key)}))


def tested_key(claim: Claim, *, checker: Key, keys: Library) -> Key:
    match claim.subject:
        case TestFile(file=file):
            run = with_input(claim.run, name=CHECKER, key=checker)
            return keys.test_key(run, test=file)
        case _:
            return checker


def tested_keyed(claims: Sequence[Claim], *, keys: Library) -> Batch:
    looked = looked_up(claims, keys=keys)
    return Batch(
        keyed=FrozenList(
            Keyed(
                unit=Unit(check=claim.run.check, subject=claim.subject),
                key=tested_key(claim, checker=key, keys=keys),
            )
            for claim, key in looked
            if not isinstance(key, UnknownName)
        ),
        unknown=unknown_of(looked),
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


def held_symbol(subject: Subject) -> Symbol | None:
    match subject:
        case Held(symbol=symbol):
            return symbol
        case _:
            return None


def surroundings(claim: Claim, *, keys: Library) -> Claimed:
    match file_of(claim.subject):
        case File() as file:
            return claimed_of(
                replace(claim, subject=WholeFile(file=file)), keys=keys
            )
        case _:
            return claimed_of(claim, keys=keys)


def coverage_of(found: Coverages, *, symbols: Iterable[Symbol]) -> Coverages:
    wanted = FrozenOrderedSet(symbols)
    kept = FrozenList(each for each in found.symbols if each.symbol in wanted)
    tests = FrozenOrderedSet(
        test
        for each in kept
        if isinstance(each, recordings.Covered)
        for test in each.tests
    )
    return Coverages(
        recordings=FrozenOrderedDict(
            (test, recording)
            for test, recording in found.recordings.items()
            if test in tests
        ),
        symbols=kept,
    )


@final
@record
class Coverage:
    found: Coverages
    extras: Mapping[Claimed, Key | UnknownName]


@final
@record
class Gathered:
    around: Claimed
    held: FrozenOrderedDict[Subject, Symbol]


def gathered(
    claims: Sequence[Claim], *, keys: Library
) -> FrozenOrderedDict[CheckRun, Gathered]:
    return FrozenOrderedDict(
        (
            run,
            Gathered(
                around=surroundings(first, keys=keys),
                held=FrozenOrderedDict(
                    (claim.subject, symbol)
                    for claim in members
                    if (symbol := held_symbol(claim.subject)) is not None
                ),
            ),
        )
        for run, members in grouped(claims, by=claim_run).items()
        for first in members[:1]
    )


def claim_run(claim: Claim) -> CheckRun:
    return claim.run


def run_keyed(
    run: CheckRun, *, gathered: Gathered, coverage: Coverage, keys: Library
) -> Batch:
    match coverage.extras.get(gathered.around):
        case None:
            return merged(())
        case UnknownName() as unknown:
            line = unknown_line(run.check, unknown=unknown)
            return Batch(keyed=FrozenList(), unknown=FrozenOrderedSet((line,)))
        case around:
            owned = keys.covered_keys(
                with_input(run, name=READINGS, key=around),
                coverages=coverage_of(
                    coverage.found, symbols=gathered.held.values()
                ),
            )
            return Batch(
                keyed=FrozenList(
                    Keyed(unit=Unit(check=run.check, subject=subject), key=key)
                    for subject, symbol in gathered.held.items()
                    if (key := owned.get(symbol)) is not None
                ),
                unknown=FrozenOrderedSet(),
            )


def covered_keyed(claims: Sequence[Claim], *, keys: Library) -> Batch:
    if not claims:
        return merged(())
    runs = gathered(claims, keys=keys)
    coverage = Coverage(
        found=keys.coverages(
            FrozenOrderedSet(
                symbol
                for each in runs.values()
                for symbol in each.held.values()
            )
        ),
        extras=keys.keys(each.around for each in runs.values()),
    )
    return merged(
        run_keyed(run, gathered=found, coverage=coverage, keys=keys)
        for run, found in runs.items()
    )


def definition_of(
    subject: Subject, *, part: Part
) -> declaration.Definition | None:
    match subject:
        case Held(
            file=file,
            symbol=Function()
            | Class()
            | Contract()
            | Constant()
            | Alias() as held,
        ):
            return declaration.Definition(
                scope=reads.named(subject),
                path=SEPARATOR.join(file.path.parts[len(part.path.parts) :]),
                name=FrozenList(held.id.qualname.parts),
                first=held.span.start.line,
                last=held.span.end.line,
            )
        case _:
            return None


def definitions_in(
    subjects: Iterable[Subject], *, part: Part
) -> FrozenList[declaration.Definition]:
    return FrozenList(
        definition
        for subject in subjects
        if (definition := definition_of(subject, part=part)) is not None
    )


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


def own_wanted(
    file: File, *, path: RepoPath, part: Part, wanted: Callable[[str], bool]
) -> bool:
    return file.role is not Role.DEPENDENCY and wanted_in(
        path, part=part, wanted=wanted
    )


def files_in(
    tree: FileTree, *, part: Part, wanted: Callable[[str], bool]
) -> FrozenList[File]:
    return FrozenList(
        node
        for path, node in tree.nodes.items()
        if isinstance(node, File)
        and own_wanted(node, path=path, part=part, wanted=wanted)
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
            shipped=claiming.shipped,
            place=claiming.place,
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
