from enum import Enum, auto
from json import dumps
from os import environ
from pathlib import Path, PurePosixPath
from typing import Final, Literal, NamedTuple, Never, assert_never, final
lazy from collections.abc import Callable, Iterable, Iterator

from librarian.core import verification
from librarian.core.digests import blob_id
from librarian.core.hermetic import TRACKED_PROCESS, RunnerProfile
from librarian.core.keys import Invocation, Part, Version
from librarian.core.outcomes import Failed, Finding, Passed
from librarian.core.selection import (
    Exactly,
    Minus,
    Settings,
    Under,
)
from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    Function,
    Position,
    Span,
    kind_of,
)
from librarian.core.tree import (
    DEPENDENCIES,
    ROOT,
    SEPARATOR,
    Directory,
    File,
    RepoPath,
    Role,
    Segment,
    Untracked,
    parse_path,
)
from librarian.core.units import (
    Check,
    Composed,
    EveryMutation,
    Included,
    InFile,
    InPart,
    Local,
    Mutant,
    NamedTest,
    Projection,
    Recorded,
    RuleCode,
    RuleFile,
    RuleGroup,
    RuleId,
    RuleTool,
    TestCase,
    Tool,
    ToolName,
    Unit,
    Whole,
)
from librarian.core.verification import ScopeName
from librarian.shell.interfaces.library import CommandGraph, Keys
from librarian.shell.outcome_scope import OUTCOME_REVISION, OUTCOME_SCOPE
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.effect import Scope, Steps, collected, do
from std.record import amend, record, stateful, to
lazy from librarian.core.hermetic import ExecutionProfile
lazy from librarian.core.keys import Key, KeyingRefused
lazy from librarian.core.outcomes import Outcome
lazy from librarian.core.resync import Synced
lazy from librarian.core.selection import Selection
lazy from librarian.core.symbols import Symbol, SymbolKind
lazy from librarian.core.tree import FileTree, InvalidPath
lazy from librarian.core.units import Reach, RuleEntry, Subject
lazy from std.schema import Malformed

from checks.base import values
from checks.base.exceptions import EXCEPTIONS
from checks.base.values import Verdict
from checks.plan import declaration
from checks.plan.units import (
    AncestorConfig,
    At,
    AtRoot,
    Everywhere,
    Matching,
    Nearest,
    PartScope,
    PerCase,
    PerFile,
    PerMutant,
    PerPart,
    PerRule,
    PerTest,
    ProjectedPart,
    named,
)
lazy from checks.base.sides import Side
lazy from checks.plan.declaration import Checker
lazy from checks.plan.units import (
    Config,
    ConfigFile,
    FoundConfig,
    Grain,
    SubjectFiles,
    Units,
    Wanted,
)

MOUNTED: Final = RepoPath(parts=FrozenList(DEPENDENCIES))
WHOLE_FILE: Final = ""


@record
class NoLibrarian:
    project: Path


@stateful
class Opened:
    keys: Keys
    part: Part
    enforced: FrozenOrderedSet[RunnerProfile] = FrozenOrderedSet()


@record
class Shipped:
    paths: FrozenList[Path]
    home: Path
    root: Path | None


class ShippedFile(NamedTuple):
    name: str
    identity: str


class ShippedEntry(NamedTuple):
    name: str
    kind: Literal["file", "directory"]
    files: FrozenList[ShippedFile]


@record
class RepositoryStandards: ...


@record
class ExternalStandards: ...


type StandardsSource = RepositoryStandards | ExternalStandards


@stateful
class Checking:
    check: str
    units: Units
    checkers: OrderedSequence[Checker]
    version: str
    standards_source: StandardsSource = RepositoryStandards()
    shipped: Shipped | None = None
    side: Side | None = None
    test_inputs: str | None = None
    arguments: FrozenList[str] = FrozenList[str]()
    execution: ExecutionProfile | None = None


@record
class Unknown:
    check: str
    name: str

    def line(self) -> str:
        return (
            f"{self.check}: {self.name} names no function in the checkout, so"
            " the check's units have no key; fix: declare the function the"
            " check runs now as its checker"
        )


@record
class Unnamed:
    check: str
    path: PurePosixPath
    base: str

    def line(self) -> str:
        return (
            f"{self.check}: `{self.path}` is no folder or file Git tracks;"
            " fix: name a tracked folder or file by its path from"
            f" {self.base}"
        )


@record
class Unavailable:
    check: str
    scope: ScopeName

    def line(self) -> str:
        return (
            f"{self.check} [{self.scope}]: a declared input could not be read or parsed;"
            " fix: correct the inputs and refresh librarian"
        )


type Unkeyed = Unknown | Unnamed | Unavailable


def outcome_environment(
    environment: OrderedMapping[str, str],
) -> OrderedMapping[str, str]:
    scoped = (OUTCOME_SCOPE, OUTCOME_REVISION)
    if not any(name in environment or name in environ for name in scoped):
        return FrozenOrderedDict.of(environ)
    inherited = FrozenOrderedDict.of_pairs(
        (name, value) for name, value in environ.items() if name not in scoped
    )
    settings = FrozenOrderedDict.of_pairs(
        (name, value)
        for name in scoped
        if (value := environment.get(name)) is not None
    )
    return inherited | settings


@final
class Graphs:
    def __init__(self) -> None:
        self._latest: tuple[CommandGraph, Synced] | None = None

    @do
    def _reused(
        self,
        project: Path,
        *,
        environment: OrderedMapping[str, str] | None,
    ) -> Steps[Keys | None, OSError | Malformed]:
        match self._latest:
            case graph, synced:
                found = yield from Keys.at(
                    project, environment=environment, command=graph
                )
                return (
                    found
                    if isinstance(found, Keys) and found.synced == synced
                    else None
                )
            case _:
                return None

    @do
    def keys(
        self,
        project: Path,
        *,
        environment: OrderedMapping[str, str] | None = None,
    ) -> Steps[Keys | KeyingRefused | None, OSError | Malformed]:
        reused = yield from self._reused(project, environment=environment)
        if reused is not None:
            return reused
        graph = CommandGraph()
        fresh = yield from Keys.at(
            project, environment=environment, command=graph
        )
        self._latest = (
            (graph, fresh.synced) if isinstance(fresh, Keys) else None
        )
        return fresh


GRAPHS: Final = Graphs()


@do
def opened(
    project: Path,
    *,
    root: Path,
    environment: OrderedMapping[str, str] | None = None,
) -> Steps[Opened | NoLibrarian | KeyingRefused, OSError | Malformed]:
    supplied = (
        outcome_environment(environment) if environment is not None else None
    )
    match (yield from GRAPHS.keys(project, environment=supplied)):
        case None:
            return NoLibrarian(project=project)
        case Keys() as found:
            match part_at(project, root=root):
                case Part() as part:
                    return Opened(keys=found, part=part)
                case invalid:
                    return invalid
        case failed:
            return failed


class Warmup(Enum):
    INDEX = auto()
    REACHABILITY = auto()


@do
def warmed(
    folder: Path,
    *,
    prepare: Warmup = Warmup.INDEX,
) -> Steps[None, OSError | Malformed]:
    match (yield from GRAPHS.keys(folder)):
        case Keys() as keys if prepare is Warmup.REACHABILITY:
            keys.analysis.warm_reachability()
        case _:
            pass


def part_at(project: Path, *, root: Path) -> Part | InvalidPath:
    inside = project.resolve().relative_to(root.resolve()).parts
    if not inside:
        return Part(path=ROOT)
    match parse_path(SEPARATOR.join(inside)):
        case RepoPath() as path:
            return Part(path=path)
        case invalid:
            return invalid


def repo_path(path: Path, *, root: Path) -> RepoPath | None:
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        return None
    match parse_path(resolved.relative_to(root).as_posix()):
        case RepoPath() as found:
            return found
        case _:
            return None


def named_by(file: Path, *, home: Path) -> str:
    return (
        file.relative_to(home).as_posix()
        if file.is_relative_to(home)
        else file.name
    )


def external_file(path: Path) -> str:
    return blob_id(path.read_bytes()) if path.is_file() else "missing"


def shipped_file(path: Path, *, root: Path | None, keys: Keys) -> str:
    at = repo_path(path, root=root) if root is not None else None
    file = tracked(keys.tree, path=at) if at is not None else None
    if file is None:
        return external_file(path)
    return keys.codebase.body_digest(file)


def shipped_entry(path: Path, *, shipped: Shipped, keys: Keys) -> ShippedEntry:
    name = named_by(path, home=shipped.home)
    if not path.is_dir():
        identity = shipped_file(path, root=shipped.root, keys=keys)
        return ShippedEntry(
            name=name,
            kind="file",
            files=FrozenList(ShippedFile(name="", identity=identity)),
        )
    return ShippedEntry(
        name=name,
        kind="directory",
        files=FrozenList.of(
            ShippedFile(
                name=file.relative_to(path).as_posix(),
                identity=shipped_file(file, root=shipped.root, keys=keys),
            )
            for file in sorted(path.rglob("*"))
            if file.is_file()
        ),
    )


def shipped_version(checking: Checking, *, keys: Keys) -> str:
    shipped = checking.shipped
    if shipped is None or not shipped.paths:
        return checking.version
    entries = FrozenList.of(
        shipped_entry(path.resolve(), shipped=shipped, keys=keys)
        for path in shipped.paths
    )
    return f"{checking.version} shipped={blob_id(dumps(entries).encode())}"


def version_of(
    pins: OrderedMapping[str, str],
    *,
    outside: str | None,
) -> str:
    return " ".join((
        *(f"{name}={version}" for name, version in pins.items()),
        *((f"standards={outside}",) if outside is not None else ()),
    ))


def tracked(tree: FileTree, *, path: RepoPath) -> File | None:
    match tree.file(path):
        case File() as found:
            return found
        case _:
            return None


def repository_under(directory: Directory, *, tree: FileTree) -> Selection:
    whole = Under(directory=directory)
    match tree.directory(MOUNTED):
        case Directory() as mounted if directory == tree.root:
            return Minus(base=whole, without=Under(directory=mounted))
        case _:
            return whole


def folders_up(part: Part) -> Iterator[RepoPath]:
    parts = part.path.parts
    yield from (
        RepoPath(parts=FrozenList.of(parts[:level]))
        for level in range(len(parts), -1, -1)
    )


def config_selection(
    file: ConfigFile,
    *,
    part: Part,
    tree: FileTree,
) -> Selection | None:
    match file:
        case Everywhere():
            return repository_under(tree.root, tree=tree)
        case At(path=path):
            found = tracked(tree, path=path)
        case AtRoot(name=name):
            found = tracked(tree, path=ROOT.child(name))
        case Nearest(name=name):
            found = next(
                (
                    each
                    for folder in folders_up(part)
                    if (each := tracked(tree, path=folder.child(name)))
                    is not None
                ),
                None,
            )
        case AncestorConfig(marker=marker, names=names):
            found = ancestor_config(part, tree=tree, marker=marker, names=names)
        case _:
            assert_never(file)
    return Exactly(file=found) if found is not None else None


def config_folders(
    part: Part,
    *,
    marker: Segment,
    tree: FileTree,
) -> Iterator[RepoPath]:
    folders = folders_up(part)
    for folder in folders:
        if tracked(tree, path=folder.child(marker)) is not None:
            yield folder
            yield from folders
            return


def ancestor_config(
    part: Part,
    *,
    tree: FileTree,
    marker: Segment,
    names: OrderedSequence[Segment],
) -> File | None:
    return next(
        (
            found
            for folder in config_folders(part, marker=marker, tree=tree)
            for name in names
            if (found := tracked(tree, path=folder.child(name))) is not None
        ),
        None,
    )


def settings_of(
    config: Iterable[Config],
    *,
    part: Part,
    tree: FileTree,
) -> Iterator[Settings]:
    yield from (
        Settings(of=found, under=each.under)
        for each in config
        if (found := config_selection(each.file, part=part, tree=tree))
        is not None
    )


def rules_of(
    checking: Checking,
    *,
    keys: Keys,
) -> FrozenList[RuleEntry] | Unknown:
    tool = RuleTool(id=RuleId(checking.units.tool or checking.check))
    match checking.standards_source:
        case ExternalStandards():
            return FrozenList(tool)
        case _ if not checking.checkers:
            return FrozenList(tool)
        case _:
            pass
    found = FrozenList.of(
        (
            checker,
            keys.codebase.symbol(
                str(checker.module), qualname=checker.qualname
            ),
        )
        for checker in checking.checkers
    )
    missing = next((each for each, symbol in found if symbol is None), None)
    if missing is not None:
        return Unknown(
            check=checking.check,
            name=f"{missing.module}.{missing.qualname}",
        )
    adapters = FrozenList.of(
        RuleCode(symbol=symbol) for _, symbol in found if symbol is not None
    )
    return (
        FrozenList(tool, *adapters)
        if checking.units.tool is not None
        else adapters
    )


def check_of(
    checking: Checking,
    *,
    reach: Reach,
    growing: Growing,
) -> Check | Unknown:
    keys, part = growing.keys, growing.part
    units = checking.units
    discovered = growing.discovered.get(checking.check, FrozenList[Config]())
    config = units.config + discovered
    tool = Tool(
        name=ToolName(units.tool or checking.check),
        version=Version(shipped_version(checking, keys=keys)),
        configs=units.configs,
        scans=units.scans,
    )
    settings = FrozenList.of(settings_of(config, part=part, tree=keys.tree))
    arguments = FrozenList(
        checking.check,
        *checking.arguments,
        *(
            ("part", str(part.path))
            if isinstance(units.grain, PerPart | ProjectedPart)
            and units.grain.scope is PartScope.WHOLE
            else ()
        ),
        *(
            ("test-inputs-v1", checking.test_inputs)
            if checking.test_inputs is not None
            else ()
        ),
    )
    execution = (
        TRACKED_PROCESS
        if checking.execution is None and units.tool == "pytest"
        else checking.execution
    )
    match rules_of(checking, keys=keys):
        case Unknown() as unknown:
            return unknown
        case rules:
            entries = FrozenList(
                *rules, *supporting_files(units, keys=keys, part=part)
            )
    match entries:
        case [single]:
            rule = single
        case _:
            rule = RuleGroup(rules=entries)
    return Check(
        tool=tool,
        rule=rule,
        config=settings,
        reach=reach,
        invocation=Invocation(arguments=arguments),
        execution=execution,
    )


def wanted_of(files: SubjectFiles, *, otherwise: Wanted) -> Wanted:
    match files:
        case Matching(wanted=wanted):
            return wanted
        case _:
            return otherwise


def symbols_of(keys: Keys, *, file: File) -> FrozenList[Symbol]:
    match keys.symbols_in(file):
        case Untracked():
            return FrozenList()
        case found:
            return found


type By = Callable[[str], Checking | None]


def mutants_in(
    files: Iterable[File],
    *,
    keys: Keys,
    kinds: OrderedSet[SymbolKind],
) -> Iterator[Mutant]:
    yield from (
        Mutant(symbol=symbol, mutation=EveryMutation())
        for file in files
        if file.role is Role.SOURCE
        for symbol in symbols_of(keys, file=file)
        if kind_of(symbol) in kinds
    )


def supporting_files(
    units: Units,
    *,
    keys: Keys,
    part: Part,
) -> Iterator[RuleFile]:
    dependencies = FrozenOrderedSet.of(
        item
        for path in units.support
        if (file := tracked(keys.tree, path=within(part, path=path)))
        is not None
        for item in (file, *keys.codebase.dependencies_of(file))
    )
    yield from (RuleFile(file=dependency) for dependency in dependencies)


def importing_tests(
    covering: Checking | None,
    *,
    tested: Check,
    growing: Growing,
) -> OrderedMapping[RepoPath, FrozenOrderedSet[Unit]]:
    match covering:
        case Checking(units=declaration_units) if isinstance(
            declaration_units.grain, PerTest
        ):
            tests = files_of(
                declaration_units.grain, checking=covering, growing=growing
            )
        case _:
            return FrozenOrderedDict()
    return FrozenOrderedDict.of_pairs(
        (
            path,
            FrozenOrderedSet.of(
                Unit(
                    check=tested, subject=NamedTest(file=test, name=WHOLE_FILE)
                )
                for test in consumers
            ),
        )
        for path, consumers in growing.keys.codebase.consumers(tests).items()
    )


def mutated(
    grain: PerMutant,
    *,
    checking: Checking,
    growing: Growing,
    files: Iterable[File],
) -> Iterator[verification.Target] | Unknown:
    keys = growing.keys
    match covering := growing.by(grain.by):
        case None:
            tested = Check(
                tool=Tool(name=ToolName(grain.by), version=Version("")),
                rule=RuleTool(id=RuleId(grain.by)),
                config=FrozenList(),
                reach=Recorded(),
            )
        case _:
            match check_of(covering, reach=Recorded(), growing=growing):
                case Unknown() as unknown:
                    return unknown
                case tested:
                    pass
    match check_of(checking, reach=Composed(by=tested), growing=growing):
        case Unknown() as unknown:
            return unknown
        case check:
            tests = importing_tests(covering, tested=tested, growing=growing)
            return (
                verification.Target(
                    scope=named(subject),
                    unit=Unit(check=check, subject=subject),
                    tests=tests.get(subject.symbol.id.path, FrozenOrderedSet()),
                )
                for subject in mutants_in(files, keys=keys, kinds=grain.kinds)
            )


def rule_of(
    rule: str,
    *,
    path: Path,
    keys: Keys,
    root: Path,
) -> RuleEntry | None:
    found = repo_path(path, root=root)
    file = tracked(keys.tree, path=found) if found is not None else None
    if file is not None:
        return RuleFile(file=file)
    match external_file(path):
        case "missing":
            return None
        case digest:
            return RuleTool(id=RuleId(f"{rule} {digest}"))


def ruled(
    grain: PerRule,
    *,
    checking: Checking,
    growing: Growing,
) -> verification.FileScan | Unknown | Unavailable:
    keys = growing.keys
    declared = grain.rules()
    definitions = FrozenOrderedDict.of_pairs(
        (name, rule_of(name, path=Path(path), keys=keys, root=growing.root))
        for name, path in declared.items()
    )
    for name, definition in definitions.items():
        if definition is None:
            return Unavailable(
                check=checking.check,
                scope=ScopeName(f"{name} {declared.get(name)}"),
            )
    match check_of(checking, reach=Local(), growing=growing):
        case Unknown() as unknown:
            return unknown
        case check:
            return verification.FileScan(
                units=verification.ScanUnits.FILE,
                check=check,
                files=FrozenOrderedSet.of(
                    files_of(grain, checking=checking, growing=growing)
                ),
                rules=FrozenOrderedDict.of_pairs(
                    (
                        RuleId(name),
                        verification.RuleSelection(
                            definition=definition,
                            arguments=grain.arguments.get(name, FrozenList()),
                        ),
                    )
                    for name, definition in definitions.items()
                    if definition is not None
                ),
            )


def named_in(
    tree: FileTree,
    *,
    base: RepoPath,
    path: PurePosixPath,
) -> RepoPath | None:
    match parse_path(SEPARATOR.join((*base.parts, *path.parts))):
        case RepoPath() as at if at in tree.nodes:
            return at
        case _:
            return None


def command_inputs(
    checking: Checking,
    *,
    grain: PerPart,
    growing: Growing,
) -> Included | Unnamed:
    selected = FrozenList.of(
        named_in(growing.keys.tree, base=at, path=path)
        or Unnamed(check=checking.check, path=path, base=base)
        for paths, at, base in (
            (grain.paths, growing.part.path, "the part's folder"),
            (grain.reads, ROOT, "the repository root"),
        )
        for path in paths
    )
    if missing := next(
        (each for each in selected if isinstance(each, Unnamed)), None
    ):
        return missing
    return Included(
        paths=FrozenOrderedSet.of(
            each for each in selected if isinstance(each, RepoPath)
        )
    )


def whole_of(grain: PerPart | ProjectedPart, *, part: Part) -> Subject:
    return Whole() if grain.scope is PartScope.WHOLE else InPart(part=part)


@stateful
class Growing:
    keys: Keys
    part: Part
    root: Path
    otherwise: Callable[[Checking], Wanted]
    by: By
    enforced: FrozenOrderedSet[RunnerProfile] = FrozenOrderedSet()
    projections: FrozenOrderedDict[str, Key | None] = FrozenOrderedDict()
    discovered: FrozenOrderedDict[str, FrozenList[Config]] = FrozenOrderedDict()


@do
def projected(
    checking: Checking,
    *,
    grain: ProjectedPart,
) -> Steps[tuple[str, Key | None], Never, Scope]:
    digest = yield from grain.digest()
    return checking.check, digest


@do
def discovered_config(
    checking: Checking,
    *,
    found: FoundConfig,
) -> Steps[tuple[str, FrozenList[Config]], Never]:
    config = yield from found()
    return checking.check, FrozenList.of(config)


def covering_of(checking: Checking, *, growing: Growing) -> Checking | None:
    match checking.units.grain:
        case PerMutant(by=by):
            return growing.by(by)
        case _:
            return None


@do
def grown(
    checkings: OrderedSequence[Checking],
    *,
    growing: Growing,
) -> Steps[Growing, Never, Scope]:
    projections = yield from collected(
        projected(checking, grain=grain)
        for checking in checkings
        if isinstance(grain := checking.units.grain, ProjectedPart)
    )
    covering = (covering_of(each, growing=growing) for each in checkings)
    discovered = yield from collected(
        discovered_config(checking, found=found)
        for checking in (*checkings, *covering)
        if checking is not None and (found := checking.units.found) is not None
    )
    return amend(
        growing,
        to(
            Growing,
            projections=FrozenOrderedDict.of_pairs(projections),
            discovered=FrozenOrderedDict.of_pairs(discovered),
        ),
    )


def reach_of(
    grain: PerFile | PerCase | PerTest | PerPart | ProjectedPart,
    *,
    checking: Checking,
    growing: Growing,
) -> Reach | Unnamed | Unavailable:
    match grain:
        case PerFile(reach=reach):
            return reach
        case ProjectedPart():
            digest = growing.projections.get(checking.check)
            return (
                Local(inputs=Projection(digest=digest))
                if digest is not None
                else Unavailable(
                    check=checking.check,
                    scope=named(whole_of(grain, part=growing.part)),
                )
            )
        case PerPart() if grain.paths or grain.reads:
            match command_inputs(checking, grain=grain, growing=growing):
                case Unnamed() as missing:
                    return missing
                case inputs:
                    return Local(inputs=inputs)
        case PerPart():
            return Local()
        case _:
            return Recorded()


def files_of(
    grain: Grain,
    *,
    checking: Checking,
    growing: Growing,
) -> Iterator[File]:
    match grain:
        case PerPart() | ProjectedPart():
            return
        case _:
            wanted = wanted_of(
                grain.files, otherwise=growing.otherwise(checking)
            )
            depth = len(growing.part.path.parts)
            yield from (
                file
                for file in growing.keys.codebase.files_in(growing.part)
                if wanted(PurePosixPath(*file.path.parts[depth:]))
            )


def subjects_of(
    grain: PerFile | PerPart | ProjectedPart | PerCase | PerTest,
    *,
    files: Iterable[File],
    growing: Growing,
) -> Iterator[Subject]:
    match grain:
        case PerPart() | ProjectedPart():
            yield whole_of(grain, part=growing.part)
        case PerCase():
            yield from (
                subject
                for file in files
                for subject in growing.keys.codebase.tests_in(file)
            )
        case PerTest():
            yield from (NamedTest(file=file, name=WHOLE_FILE) for file in files)
        case PerFile():
            yield from (InFile(file=file) for file in files)
        case _:
            assert_never(grain)


def requested(
    checking: Checking,
    *,
    growing: Growing,
) -> verification.Request | Unkeyed:
    keys = growing.keys
    grain = checking.units.grain
    match grain:
        case PerRule():
            return ruled(grain, checking=checking, growing=growing)
        case PerMutant():
            match mutated(
                grain,
                checking=checking,
                growing=growing,
                files=files_of(grain, checking=checking, growing=growing),
            ):
                case Unknown() as absent:
                    return absent
                case targets:
                    return FrozenList.of(targets)
        case _:
            reach = reach_of(grain, checking=checking, growing=growing)
    match reach:
        case Unnamed() | Unavailable():
            return reach
        case _:
            pass
    match check_of(checking, reach=reach, growing=growing):
        case Unknown() as unknown:
            return unknown
        case check:
            files = files_of(grain, checking=checking, growing=growing)
            return FrozenList.of(
                verification.Target(
                    scope=named(subject),
                    unit=Unit(
                        check=subject_check(
                            subject,
                            check=check,
                            units=checking.units,
                            tree=keys.tree,
                        ),
                        subject=subject,
                    ),
                )
                for subject in subjects_of(grain, files=files, growing=growing)
            )


def subject_check(
    subject: Subject,
    *,
    check: Check,
    units: Units,
    tree: FileTree,
) -> Check:
    match subject:
        case InFile(file=file) if units.file_config:
            inputs = FrozenList.of(
                settings_of(
                    units.file_config,
                    part=Part(path=file.path.parent),
                    tree=tree,
                )
            )
            return amend(check, to(Check, config=check.config + inputs))
        case _:
            return check


@record
class Batch:
    plan: verification.Plan
    unknown: FrozenList[str]


def empty_plan(checking: Checking, *, growing: Growing) -> str | None:
    grain = checking.units.grain
    files = FrozenList.of(files_of(grain, checking=checking, growing=growing))
    match grain:
        case PerPart() | ProjectedPart():
            scope = named(whole_of(grain, part=growing.part))
        case PerMutant():
            match next(
                mutants_in(files, keys=growing.keys, kinds=grain.kinds), None
            ):
                case None:
                    return None
                case first:
                    scope = named(first)
        case _:
            match files:
                case [first_file, *_]:
                    scope = str(first_file.path)
                case _:
                    return None
    return (
        f"{checking.check} [{scope}]: no units were planned for matching subjects;"
        " fix: correct the check's unit declaration"
    )


def refused(refusal: verification.Refusal) -> str:
    return (
        f"{refusal.check} [{refusal.scope}]: {refusal.reason};"
        " fix: correct the inputs and refresh librarian"
    )


@record
class Requests:
    known: FrozenOrderedDict[str, verification.Request]
    unknown: FrozenList[str]


@do
def requests(
    checkings: Iterable[Checking],
    *,
    growing: Growing,
) -> Steps[Requests, Never, Scope]:
    declarations = FrozenList.of(checkings)
    ready = yield from grown(declarations, growing=growing)
    return requested_all(declarations, growing=ready)


def requested_all(
    declarations: OrderedSequence[Checking],
    *,
    growing: Growing,
) -> Requests:
    found = FrozenOrderedDict.of_pairs(
        (checking.check, requested(checking, growing=growing))
        for checking in declarations
    )
    known: FrozenOrderedDict[str, verification.Request] = (
        FrozenOrderedDict.of_pairs(
            (check, request)
            for check, request in found.items()
            if isinstance(request, FrozenList | verification.FileScan)
        )
    )
    return Requests(
        known=known,
        unknown=FrozenList(
            *(
                each.line()
                for each in found.values()
                if isinstance(each, Unknown | Unnamed | Unavailable)
            ),
            *(
                error
                for checking in declarations
                if known.get(checking.check) == ()
                and (error := empty_plan(checking, growing=growing)) is not None
            ),
        ),
    )


@do
def keyed(
    checkings: Iterable[Checking],
    *,
    growing: Growing,
) -> Steps[Batch, Never, Scope]:
    selected = yield from requests(checkings, growing=growing)
    plan = growing.keys.plan(
        selected.known, part=growing.part, enforced=growing.enforced
    )
    return Batch(
        plan=plan,
        unknown=selected.unknown + FrozenList.of(map(refused, plan.refusals)),
    )


def within(part: Part, *, path: PurePosixPath | None) -> RepoPath:
    if path is None:
        return part.path
    match parse_path(SEPARATOR.join((*part.path.parts, *path.parts))):
        case RepoPath() as found:
            return found
        case _:
            return part.path


def stored(finding: values.Finding, *, part: Part) -> Finding:
    at = (
        Position(line=finding.line, column=0)
        if finding.line is not None
        else None
    )
    return Finding(
        path=within(part, path=finding.path),
        span=Span(start=at, end=at) if at is not None else None,
        rule=finding.rule,
        message=finding.message,
    )


def place_of(keyed: verification.Planned) -> str:
    match keyed.unit:
        case Unit(subject=TestCase(test=test) | Mutant(symbol=test)):
            return str(test.id)
        case _:
            return keyed.scope


def owner_at(
    finding: values.Finding,
    *,
    keys: Keys,
    part: Part,
) -> FrozenList[str]:
    match finding:
        case values.Finding(path=PurePosixPath() as path, line=int() as line):
            file = tracked(keys.tree, path=within(part, path=path))
        case _:
            return FrozenList()
    if file is None:
        return FrozenList()
    match keys.owner(file, line=line):
        case Untracked():
            return FrozenList()
        case symbol:
            return FrozenList(str(symbol.id))


@stateful
class Observing:
    grain: Grain
    verdict: values.Verdict
    ran: FrozenList[verification.Planned]


def places(
    finding: values.Finding,
    *,
    ran: Observing,
    keys: Keys,
    part: Part,
) -> Iterator[str]:
    match ran.grain:
        case PerPart() | ProjectedPart():
            yield from (place_of(each) for each in ran.ran)
        case PerRule() if all(
            isinstance(each.unit.subject, InPart) for each in ran.ran
        ):
            yield from (each.scope for each in ran.ran)
        case PerRule() if finding.path == EXCEPTIONS:
            yield from (each.scope for each in ran.ran[:1])
        case PerRule():
            if finding.path is not None:
                yield str(within(part, path=finding.path))
        case PerFile() | PerTest():
            if finding.path is not None:
                yield str(within(part, path=finding.path))
        case PerCase() | PerMutant():
            yield from owner_at(finding, keys=keys, part=part)
        case _:
            assert_never(ran.grain)


def placed(
    ran: Observing,
    *,
    keys: Keys,
    part: Part,
) -> OrderedMapping[str, FrozenList[values.Finding]] | None:
    verdict = ran.verdict
    if verdict.owned:
        return FrozenOrderedDict.of(verdict.owned)
    own = FrozenOrderedSet.of(place_of(each) for each in ran.ran)
    found = FrozenList.of(
        (
            finding,
            FrozenList.of(
                place
                for place in places(finding, ran=ran, keys=keys, part=part)
                if place in own
            ),
        )
        for finding in verdict.findings
    )
    return by_place(found)


def by_place(
    found: OrderedSequence[tuple[values.Finding, OrderedSequence[str]]],
) -> OrderedMapping[str, FrozenList[values.Finding]] | None:
    if any(not where for _, where in found):
        return None
    return FrozenOrderedDict.of_pairs(
        (place, FrozenList.of(each for each, where in found if place in where))
        for place in FrozenOrderedSet.of(
            place for _, where in found for place in where
        )
    )


UNPLACED: Final = values.Reason(
    text="a finding names no path of a unit in this run, so every unit fails",
    fix="report each finding with the path of the file it is in",
)


def charged(
    ran: Observing,
    *,
    found: OrderedMapping[str, FrozenList[values.Finding]],
) -> values.Verdict:
    verdict = ran.verdict
    return amend(
        verdict,
        to(
            Verdict,
            owned=FrozenOrderedDict.of(found),
            passed=FrozenOrderedSet(
                *verdict.passed,
                *(
                    place
                    for each in ran.ran
                    if (place := place_of(each)) not in found
                ),
            ),
        ),
    )


def spread(ran: Observing, *, failed: values.Failed) -> values.Verdict:
    match failed:
        case values.Failed(reason=None):
            return amend(
                ran.verdict, to(Verdict, status=values.Failed(reason=UNPLACED))
            )
        case _:
            return ran.verdict


def attributed(ran: Observing, *, keys: Keys, part: Part) -> values.Verdict:
    match ran.verdict:
        case values.Verdict(
            status=values.Failed() as failed,
            findings=[_, *_],
            owned=owned,
        ) if not owned:
            found = placed(ran, keys=keys, part=part)
            return (
                charged(ran, found=found)
                if found is not None
                else spread(ran, failed=failed)
            )
        case _:
            return ran.verdict


def outcome_of(
    findings: OrderedSequence[values.Finding],
    *,
    part: Part,
) -> Outcome | None:
    if any(each.path is None for each in findings):
        return None
    match FrozenList.of(stored(each, part=part) for each in findings):
        case [first, *rest]:
            return Failed(first=first, rest=FrozenList.of(rest))
        case _:
            return Passed()


def observed(
    ran: Observing,
    *,
    part: Part,
) -> OrderedMapping[ScopeName, Outcome | None]:
    return FrozenOrderedDict.of_pairs(
        (each.scope, outcome_for(ran.verdict, place=place_of(each), part=part))
        for each in ran.ran
    )


def outcome_for(
    verdict: values.Verdict,
    *,
    place: str,
    part: Part,
) -> Outcome | None:
    match verdict.status:
        case values.Passed() | values.Flaky():
            return Passed()
        case values.Failed() if place in verdict.passed:
            return Passed()
        case values.Failed() if findings := verdict.owned.get(place):
            return outcome_of(findings, part=part)
        case _:
            return None


def relative_to(part: Part, *, path: RepoPath) -> str:
    return SEPARATOR.join(path.parts[len(part.path.parts) :])


def test_id(subject: Subject, *, part: Part) -> str | None:
    match subject:
        case NamedTest(file=file):
            return relative_to(part, path=file.path)
        case TestCase(test=test):
            return "::".join((
                relative_to(part, path=test.id.path),
                *test.id.qualname.parts,
            ))
        case _:
            return None


def selected_files(item: verification.Planned, *, part: Part) -> Iterator[str]:
    match item.unit.subject, item.unit.check.reach:
        case InFile(file=file), _:
            yield relative_to(part, path=file.path)
        case InPart(), Local(inputs=Included(paths=paths)):
            yield from (relative_to(part, path=path) for path in paths)
        case _:
            return


def test_scopes(
    keyed: Iterable[verification.Planned],
    *,
    part: Part,
) -> OrderedMapping[str, ScopeName]:
    return FrozenOrderedDict.of_pairs(
        (found, each.scope)
        for each in keyed
        if (found := test_id(each.unit.subject, part=part)) is not None
    )


def file_ids(
    keyed: Iterable[verification.Planned],
    *,
    part: Part,
) -> OrderedSet[str]:
    return FrozenOrderedSet.of(
        file for item in keyed for file in selected_files(item, part=part)
    )


def definition_of(
    subject: Subject,
    *,
    part: Part,
) -> declaration.Definition | None:
    match subject:
        case Mutant(
            symbol=Function()
            | Class()
            | Contract()
            | Constant()
            | Alias() as held,
        ):
            return declaration.Definition(
                scope=named(subject),
                path=PurePosixPath(relative_to(part, path=held.id.path)),
                name=FrozenList.of(held.id.qualname.parts),
                first=held.span.start.line,
                last=held.span.end.line,
            )
        case _:
            return None


def definitions_in(
    keyed: Iterable[verification.Planned],
    *,
    part: Part,
) -> Iterator[declaration.Definition]:
    yield from (
        found
        for item in keyed
        if (found := definition_of(item.unit.subject, part=part)) is not None
    )
