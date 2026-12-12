from dataclasses import field, replace
from functools import partial
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import PurePosixPath
from typing import (
    Final,
    NewType,
    NotRequired,
    Protocol,
    TypedDict,
    assert_never,
    final,
)
lazy from collections.abc import Callable, Iterable, Mapping, Sequence
lazy from pathlib import Path

from librarian.core import recordings
from librarian.core.digests import Digest
from librarian.core.holds import Aspect, CheckRun, Claimed, Read
from librarian.core.keys import (
    KEY_FORMAT,
    CheckName,
    InputName,
    Part,
    Scope,
    Tool,
    Version,
)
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
    UsedBy,
    Uses,
)
from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    Function,
    TopLevel,
    kind_of,
)
from librarian.core.tree import (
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
    grouped,
)
from std.decode import decoded_json
from std.record import record
from std.result import Ok
from std.schema import JsonValue
lazy from librarian.core.keys import Key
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
lazy from checks.base.pins import Pins
lazy from checks.plan.attribution import Owner
lazy from checks.plan.reads import (
    ConfigFile,
    Found,
    Keying,
    Locate,
    Reading,
    Subject,
)

Revision = NewType("Revision", str)
DIRECT_URL: Final = "direct_url.json"
IN_TREE: Final = Version("in-tree")
READINGS: Final = InputName("readings")
STANDARDS: Final = "checks"
LIBRARIAN: Final = "librarian"
SOURCE: Final = "src"
SHIPPED: Final = ("packages/*/src", "packages/*/config")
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
    ) -> FrozenOrderedDict[Claimed, Key]: ...

    def test_key(self, run: CheckRun, *, test: File) -> Key: ...

    def coverages(self, subjects: Iterable[Symbol]) -> Coverages: ...

    def covered_keys(
        self, run: CheckRun, *, coverages: Coverages
    ) -> FrozenOrderedDict[Symbol, Key]: ...


@final
@record
class Installed:
    revision: Revision


@final
@record
class InTree: ...


type Origin = Installed | InTree


@final
@record
class NoLibrarian:
    project: Path


class VcsInfo(TypedDict, extra_items=JsonValue):
    commit_id: str


class DirectUrl(TypedDict, extra_items=JsonValue):
    vcs_info: NotRequired[VcsInfo]


def origin_of(name: str) -> Origin:
    try:
        found = distribution(name)
    except PackageNotFoundError:
        return InTree()
    match found.read_text(DIRECT_URL):
        case None:
            return Installed(revision=Revision(found.version))
        case text:
            match decoded_json(text, schema=DirectUrl):
                case Ok({"vcs_info": {"commit_id": commit}}):
                    return Installed(revision=Revision(commit))
                case _:
                    return InTree()


def standards_origin() -> Origin:
    return origin_of(STANDARDS)


def standards_home() -> Path | None:
    return next(
        (
            folder
            for folder in Path(__file__).resolve().parents
            if Path(folder, STANDARDS, SOURCE).is_dir()
        ),
        None,
    )


def checker_folders(root: Path, *, home: Path) -> FrozenList[PurePosixPath]:
    inside = root.resolve()
    if not home.is_relative_to(inside):
        return FrozenList()
    found = (
        home / STANDARDS / SOURCE,
        *(
            folder
            for shipped in SHIPPED
            for folder in sorted(home.glob(shipped))
        ),
    )
    return FrozenList(
        PurePosixPath(folder.relative_to(inside).as_posix())
        for folder in found
        if folder.is_dir()
    )


def checker_readings(
    origin: Origin, *, root: Path, home: Path
) -> FrozenList[Reading]:
    match origin:
        case InTree():
            paths = checker_folders(root, home=home)
            return FrozenList((Named(base=Base.ROOT, paths=paths),))
        case _:
            return FrozenList()


def with_checker(keying: Keying, *, checker: Sequence[Reading]) -> Keying:
    match keying:
        case Claims() | Covered() | Corpus() if checker:
            readings = FrozenList((*keying.readings, *checker))
            return replace(keying, readings=readings)
        case _:
            return keying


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


def version_of(origin: Origin) -> Version:
    match origin:
        case Installed(revision=revision):
            return Version(revision)
        case _:
            return IN_TREE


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
    tools: Sequence[str], *, pins: Pins, standards: Origin, toolchain: str
) -> FrozenOrderedDict[Tool, Version]:
    return FrozenOrderedDict({
        **{
            Tool(tool): Version(version)
            for tool, version in pins.versions().items()
            if tool in tools
        },
        TOOLCHAIN: Version(toolchain),
        Tool(STANDARDS): version_of(standards),
        Tool(LIBRARIAN): Version(KEY_FORMAT),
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


def under(part: Part, *, tree: FileTree) -> Selection:
    match tree.directory(part.path):
        case Directory() as directory:
            return Under(directory=directory)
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


def related_read(
    reading: Body | Signatures | Users | LockedImports | Presence,
    *,
    own: Selection,
    keys: Library,
) -> Read:
    match reading:
        case Body():
            return Read(selection=own, aspect=Aspect.BODY)
        case Signatures(kinds=kinds):
            used = Uses(of=own, within=keys.all_symbols, kinds=kinds)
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
    whole = Under(directory=tree.root)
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


@final
@record
class Claim:
    keying: Keying
    subject: Subject
    run: CheckRun
    found: FrozenList[Found] = field(default_factory=FrozenList)


def claimed_of(claim: Claim, *, keys: Library) -> Claimed | Key:
    match claim.keying, claim.subject:
        case TestRuns(), TestFile(file=file):
            return keys.test_key(claim.run, test=file)
        case (Claims() | Covered() | Corpus()) as declared, subject:
            return Claimed(
                run=claim.run,
                reads=reads_of(
                    declared, subject=subject, keys=keys, found=claim.found
                ),
            )
        case _:
            return Claimed(run=claim.run, reads=FrozenList())


@final
@record
class Asked:
    claim: Claim
    asked: Claimed | Key


def key_in(found: Mapping[Claimed, Key], *, asked: Claimed | Key) -> Key | None:
    match asked:
        case Claimed():
            return found.get(asked)
        case key:
            return key


def keyed(
    claims: Sequence[Claim], *, keys: Library
) -> FrozenList[Keyed[Subject, Key]]:
    return FrozenList((
        *claimed_keyed(
            FrozenList(
                claim
                for claim in claims
                if not isinstance(claim.keying, Covered)
            ),
            keys=keys,
        ),
        *covered_keyed(
            FrozenList(
                claim for claim in claims if isinstance(claim.keying, Covered)
            ),
            keys=keys,
        ),
    ))


def claimed_keyed(
    claims: Sequence[Claim], *, keys: Library
) -> FrozenList[Keyed[Subject, Key]]:
    asked = FrozenList(
        Asked(claim=claim, asked=claimed_of(claim, keys=keys))
        for claim in claims
    )
    found = keys.keys(
        each.asked for each in asked if isinstance(each.asked, Claimed)
    )
    return FrozenList(
        Keyed(
            unit=Unit(check=each.claim.run.check, subject=each.claim.subject),
            key=key,
        )
        for each in asked
        if (key := key_in(found, asked=each.asked)) is not None
    )


def held_symbol(subject: Subject) -> Symbol | None:
    match subject:
        case Held(symbol=symbol):
            return symbol
        case _:
            return None


def surroundings(claim: Claim, *, keys: Library) -> Claimed:
    match claim.keying, file_of(claim.subject):
        case Covered() as declared, File() as file:
            reads = reads_of(
                declared,
                subject=WholeFile(file=file),
                keys=keys,
                found=claim.found,
            )
        case _:
            reads = FrozenList()
    return Claimed(run=claim.run, reads=reads)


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
    extras: FrozenOrderedDict[Claimed, Key]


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
) -> FrozenList[Keyed[Subject, Key]]:
    readings = FrozenOrderedDict({
        READINGS: Digest(coverage.extras[gathered.around])
    })
    owned = keys.covered_keys(
        replace(run, inputs=readings),
        coverages=coverage_of(coverage.found, symbols=gathered.held.values()),
    )
    return FrozenList(
        Keyed(unit=Unit(check=run.check, subject=subject), key=key)
        for subject, symbol in gathered.held.items()
        if (key := owned.get(symbol)) is not None
    )


def covered_keyed(
    claims: Sequence[Claim], *, keys: Library
) -> FrozenList[Keyed[Subject, Key]]:
    if not claims:
        return FrozenList()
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
    return FrozenList(
        each
        for run, found in runs.items()
        for each in run_keyed(run, gathered=found, coverage=coverage, keys=keys)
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


def files_in(
    tree: FileTree, *, part: Part, wanted: Callable[[str], bool]
) -> FrozenList[File]:
    return FrozenList(
        node
        for path, node in tree.nodes.items()
        if isinstance(node, File) and wanted_in(path, part=part, wanted=wanted)
    )


def claims_of(
    keying: Keying,
    *,
    check: str,
    library: Opened,
    files: Sequence[File],
    pins: Mapping[Tool, Version],
) -> FrozenList[Claim]:
    part = library.part
    locates = locates_of(keying)
    return FrozenList(
        Claim(
            keying=keying,
            subject=subject,
            run=run_of(check, subject=subject, part=part, pins=pins),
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
