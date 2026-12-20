from dataclasses import replace
from enum import Enum, auto
from json import dumps
from os import environ
from pathlib import Path, PurePosixPath
from typing import Final, Literal, NamedTuple, assert_never, final
lazy from collections.abc import Callable, Iterable, Iterator

from librarian.core import declared_reads, selection
from librarian.core.declarations import AlwaysRuns
from librarian.core.digests import blob_id
from librarian.core.grouping import group
from librarian.core.hermetic import TRACKED_PYTEST, RunnerProfile
from librarian.core.holds import (
    Aspect,
    Commit,
    Read,
    read_digests,
    unit_key,
    unit_keyer,
)
from librarian.core.keys import AnalyzerInputs, Invocation, Key, Part, Version
from librarian.core.outcomes import Failed, Finding, Observed, Passed
from librarian.core.probes import lookup_digests
from librarian.core.python_bindings import ModuleName
from librarian.core.reaches import Unindexed, unit_reads
from librarian.core.recordings import file_cases
from librarian.core.selection import (
    Exactly,
    Minus,
    Settings,
    Under,
    Union,
    UnknownName,
    Unparsed,
    unparsed_in,
)
from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    Function,
    Position,
    QualName,
    Span,
    kind_of,
    parse_qualname,
)
from librarian.core.tree import (
    DEPENDENCIES,
    ROOT,
    SEPARATOR,
    Directory,
    File,
    NotADirectory,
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
    InFile,
    InPart,
    Local,
    Mutant,
    NamedTest,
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
    Unsupported,
    Whole,
)
from librarian.shell.infrastructure.notes import OUTCOME_REVISION, OUTCOME_SCOPE
from librarian.shell.interfaces.library import Keys
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import record, stateful
from std.result import value
lazy from librarian.core.hermetic import ExecutionProfile
lazy from librarian.core.holds import UnitKeyer
lazy from librarian.core.keys import KeyingRefused
lazy from librarian.core.outcomes import Outcome
lazy from librarian.core.reaches import UnitKey
lazy from librarian.core.selection import Selection
lazy from librarian.core.symbols import Symbol, SymbolKind
lazy from librarian.core.tree import FileTree, InvalidPath
lazy from librarian.core.units import Reach, RuleEntry, Subject
lazy from librarian.shell.infrastructure.notes import Outcomes

from checks.base import values
from checks.base.values import ScopeName
from checks.plan import declaration
from checks.plan.units import (
    AncestorConfig,
    At,
    AtRoot,
    Everywhere,
    Keyed,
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
    Standing,
    named,
)
lazy from checks.base.sides import Side
lazy from checks.plan.declaration import Checker
lazy from checks.plan.units import (
    Config,
    ConfigFile,
    Grain,
    SubjectFiles,
    Units,
    Wanted,
)

MOUNTED: Final = RepoPath(parts=FrozenList((DEPENDENCIES,)))
WHOLE_FILE: Final = ""
NO_ELIGIBLE: Final = FrozenOrderedDict[Unit, Key]()


@final
@record
class NoLibrarian:
    project: Path


@final
@stateful
class Opened:
    keys: Keys
    part: Part
    enforced: FrozenOrderedSet[RunnerProfile] = FrozenOrderedSet()


@final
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


@final
@record
class RepositoryStandards: ...


@final
@record
class ExternalStandards: ...


type StandardsSource = RepositoryStandards | ExternalStandards


@final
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


@final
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


@final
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


type Unkeyed = Unknown | Unnamed


def outcome_environment(
    environment: OrderedMapping[str, str],
) -> OrderedMapping[str, str]:
    scoped = (OUTCOME_SCOPE, OUTCOME_REVISION)
    if not any(name in environment or name in environ for name in scoped):
        return FrozenOrderedDict.of(environ)
    inherited = FrozenOrderedDict(
        (name, value) for name, value in environ.items() if name not in scoped
    )
    settings = FrozenOrderedDict(
        (name, value)
        for name in scoped
        if (value := environment.get(name)) is not None
    )
    return inherited | settings


def opened(
    project: Path,
    *,
    root: Path,
    environment: OrderedMapping[str, str] | None = None,
) -> Opened | NoLibrarian | KeyingRefused:
    supplied = (
        outcome_environment(environment) if environment is not None else None
    )
    match Keys.at(project, environment=supplied):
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


def refreshed(found: Opened) -> Opened | KeyingRefused:
    match found.keys.refreshed():
        case Keys() as keys:
            return replace(found, keys=keys)
        case failed:
            return failed


class Warmup(Enum):
    INDEX = auto()
    REACHABILITY = auto()


def warmed(folder: Path, *, prepare: Warmup = Warmup.INDEX) -> None:
    keys = Keys.at(folder)
    if prepare is Warmup.REACHABILITY:
        match keys:
            case Keys():
                _ = declared_reads.Reach(keys.session)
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
    read = Read(selection=Exactly(file=file), aspect=Aspect.BODY)
    digests = read_digests((read,), snapshot=keys.session)
    return next(iter(digests.values()))


def shipped_entry(path: Path, *, shipped: Shipped, keys: Keys) -> ShippedEntry:
    name = named_by(path, home=shipped.home)
    if not path.is_dir():
        identity = shipped_file(path, root=shipped.root, keys=keys)
        return ShippedEntry(
            name=name,
            kind="file",
            files=FrozenList((ShippedFile(name="", identity=identity),)),
        )
    return ShippedEntry(
        name=name,
        kind="directory",
        files=FrozenList(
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
    entries = FrozenList(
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


def wanted_in(path: RepoPath, *, part: Part, wanted: Wanted) -> bool:
    depth = len(part.path.parts)
    return path.parts[:depth] == part.path.parts and wanted(
        PurePosixPath(*path.parts[depth:]),
    )


def kept(file: File, *, path: RepoPath, part: Part, wanted: Wanted) -> bool:
    return file.role is not Role.DEPENDENCY and wanted_in(
        path,
        part=part,
        wanted=wanted,
    )


def files_in(tree: FileTree, *, part: Part, wanted: Wanted) -> Iterator[File]:
    yield from (
        node
        for path, node in tree.nodes.items()
        if isinstance(node, File)
        and kept(node, path=path, part=part, wanted=wanted)
    )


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
        RepoPath(parts=FrozenList(parts[:level]))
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


def checker_symbol(checker: Checker, *, keys: Keys) -> Symbol | None:
    match parse_qualname(checker.qualname):
        case QualName() as qualname:
            found = selection.select(
                selection.Named(
                    module=ModuleName(str(checker.module)), qualname=qualname
                ),
                tree=keys.tree,
                graph=keys.session.graph,
            )
            return next(iter(selection.symbols_of(found)), None)
        case _:
            return None


def rules_of(
    checking: Checking,
    *,
    keys: Keys,
) -> FrozenList[RuleEntry] | Unknown:
    tool = RuleTool(id=RuleId(checking.units.tool or checking.check))
    match checking.standards_source:
        case ExternalStandards():
            return FrozenList((tool,))
        case _ if not checking.checkers:
            return FrozenList((tool,))
        case _:
            pass
    found = FrozenList(
        (checker, checker_symbol(checker, keys=keys))
        for checker in checking.checkers
    )
    missing = next((each for each, symbol in found if symbol is None), None)
    if missing is not None:
        return Unknown(
            check=checking.check,
            name=f"{missing.module}.{missing.qualname}",
        )
    adapters = FrozenList(
        RuleCode(symbol=symbol) for _, symbol in found if symbol is not None
    )
    return (
        FrozenList((tool, *adapters))
        if checking.units.tool is not None
        else adapters
    )


def checks_of(
    checking: Checking,
    *,
    reach: Reach,
    keys: Keys,
    part: Part,
) -> OrderedSequence[Check] | Unknown:
    units = checking.units
    config = FrozenList((
        *units.config,
        *(
            value(runtime.run(units.found(), core_limit=1))
            if units.found is not None
            else ()
        ),
    ))
    tool = Tool(
        name=ToolName(units.tool or checking.check),
        version=Version(shipped_version(checking, keys=keys)),
        configs=units.configs,
        scans=units.scans,
    )
    settings = FrozenList(settings_of(config, part=part, tree=keys.tree))
    arguments = FrozenList((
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
    ))
    execution = (
        TRACKED_PYTEST
        if checking.execution is None and units.tool == "pytest"
        else checking.execution
    )
    match rules_of(checking, keys=keys):
        case Unknown() as unknown:
            return unknown
        case rules:
            entries = FrozenList((
                *rules,
                *supporting_files(units, keys=keys, part=part),
            ))
    match entries:
        case [single]:
            rule = single
        case _:
            rule = RuleGroup(rules=entries)
    return FrozenList((
        Check(
            tool=tool,
            rule=rule,
            config=settings,
            reach=reach,
            invocation=Invocation(arguments=arguments),
            execution=execution,
        ),
    ))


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


def test_cases(file: File, *, keys: Keys) -> Iterator[Subject]:
    graph = keys.session.graph
    match file_cases(
        file.path,
        graph=graph,
        collection=keys.session.collection.for_path(file.path),
    ):
        case None:
            yield NamedTest(file=file, name=WHOLE_FILE)
        case names:
            yield from (
                TestCase(test=test, case=None)
                for name in names
                if (test := graph.by_id.get(name.test)) is not None
            )


@final
@stateful
class Grown:
    scope: ScopeName
    checks: OrderedSequence[Check]
    subject: Subject
    inputs: Union | ProjectedPart | None = None
    tests: FrozenOrderedSet[Unit] = FrozenOrderedSet[Unit]()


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


def imports_of(file: File, *, keys: Keys) -> OrderedSet[File]:
    own = Exactly(file=file)
    imports = selection.Imports(of=own, within=Under(directory=keys.tree.root))
    targets = selection.Reached(of=selection.Defines(of=own))
    reached = selection.select(
        Union(
            parts=FrozenList((
                selection.Closure(step=imports),
                selection.DefinedIn(of=targets),
            ))
        ),
        tree=keys.tree,
        graph=keys.session.graph,
    )
    return selection.files_of(reached)


def supporting_files(
    units: Units,
    *,
    keys: Keys,
    part: Part,
) -> Iterator[RuleFile]:
    dependencies = FrozenOrderedSet(
        item
        for path in units.support
        if (file := tracked(keys.tree, path=within(part, path=path)))
        is not None
        for item in (file, *imports_of(file, keys=keys))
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
    return group(
        (
            source.path,
            Unit(check=tested, subject=NamedTest(file=test, name=WHOLE_FILE)),
        )
        for test in tests
        for source in imports_of(test, keys=growing.keys)
    )


def mutated(
    grain: PerMutant,
    *,
    checking: Checking,
    growing: Growing,
    files: Iterable[File],
) -> Iterator[Grown] | Unknown:
    keys, part = growing.keys, growing.part
    match covering := growing.by(grain.by):
        case None:
            tested = Check(
                tool=Tool(name=ToolName(grain.by), version=Version("")),
                rule=RuleTool(id=RuleId(grain.by)),
                config=FrozenList(),
                reach=Recorded(),
            )
        case _:
            match checks_of(covering, reach=Recorded(), keys=keys, part=part):
                case Unknown() as unknown:
                    return unknown
                case [tested, *_]:
                    pass
                case _:
                    return iter(())
    match checks_of(checking, reach=Composed(by=tested), keys=keys, part=part):
        case Unknown() as unknown:
            return unknown
        case checks:
            stored_checks = FrozenList(checks)
            tests = importing_tests(covering, tested=tested, growing=growing)
            return (
                Grown(
                    scope=named(subject),
                    checks=stored_checks,
                    subject=subject,
                    tests=tests.get(subject.symbol.id.path, FrozenOrderedSet()),
                )
                for subject in mutants_in(files, keys=keys, kinds=grain.kinds)
            )


def rule_of(rule: str, *, path: Path, keys: Keys, root: Path) -> RuleEntry:
    found = repo_path(path, root=root)
    file = tracked(keys.tree, path=found) if found is not None else None
    if file is not None:
        return RuleFile(file=file)
    return RuleTool(id=RuleId(f"{rule} {external_file(path)}"))


def rule_scope(rule: str, *, path: RepoPath) -> ScopeName:
    return ScopeName(f"{rule} {path}")


def ruled(
    grain: PerRule,
    *,
    checking: Checking,
    growing: Growing,
) -> Iterator[Grown] | Unknown:
    keys, part = growing.keys, growing.part
    match checks_of(checking, reach=Local(), keys=keys, part=part):
        case Unknown() as unknown:
            return unknown
        case [first, *_]:
            pass
        case _:
            return iter(())
    match first.rule:
        case RuleGroup(rules=adapters):
            pass
        case RuleCode() as adapter:
            adapters = FrozenList((adapter,))
        case _:
            adapters = FrozenList()
    files = FrozenList(files_of(grain, checking=checking, growing=growing))
    definitions = (
        (
            name,
            rule_of(name, path=Path(path), keys=keys, root=growing.root),
        )
        for name, path in grain.rules().items()
    )
    checks = FrozenOrderedDict(
        (
            name,
            FrozenList((
                replace(
                    first,
                    invocation=Invocation(
                        arguments=first.invocation.arguments + arguments
                    )
                    if isinstance(first.invocation, Invocation)
                    and (arguments := grain.arguments.get(name))
                    else first.invocation,
                    rule=RuleGroup(rules=FrozenList((rule, *adapters)))
                    if adapters
                    else rule,
                ),
            )),
        )
        for name, rule in definitions
    )
    return (
        Grown(
            scope=rule_scope(rule, path=file.path),
            checks=ruling,
            subject=InFile(file=file),
        )
        for rule, ruling in checks.items()
        for file in files
    )


def named_in(
    tree: FileTree,
    *,
    base: RepoPath,
    path: PurePosixPath,
) -> Selection | None:
    match parse_path(SEPARATOR.join((*base.parts, *path.parts))):
        case RepoPath() as at:
            match tree.file(at), tree.directory(at):
                case File() as file, _:
                    return Exactly(file=file)
                case _, Directory() as directory:
                    return Under(directory=directory)
                case _:
                    return None
        case _:
            return None


def command_inputs(
    checking: Checking,
    *,
    grain: PerPart,
    growing: Growing,
) -> Union | Unnamed:
    selected = FrozenList(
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
    return Union(
        parts=FrozenList(
            each for each in selected if not isinstance(each, Unnamed)
        ),
    )


def whole_of(grain: PerPart | ProjectedPart, *, part: Part) -> Subject:
    return Whole() if grain.scope is PartScope.WHOLE else InPart(part=part)


@final
@stateful
class Growing:
    keys: Keys
    part: Part
    root: Path
    otherwise: Callable[[Checking], Wanted]
    by: By
    enforced: FrozenOrderedSet[RunnerProfile] = FrozenOrderedSet()


def reach_of(
    grain: PerFile | PerCase | PerTest | PerPart | ProjectedPart,
) -> Reach:
    match grain:
        case PerFile(reach=reach):
            return reach
        case PerPart() | ProjectedPart():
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
            yield from files_in(
                growing.keys.tree,
                part=growing.part,
                wanted=wanted_of(
                    grain.files,
                    otherwise=growing.otherwise(checking),
                ),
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
                for subject in test_cases(file, keys=growing.keys)
            )
        case PerTest():
            yield from (NamedTest(file=file, name=WHOLE_FILE) for file in files)
        case PerFile():
            yield from (InFile(file=file) for file in files)
        case _:
            assert_never(grain)


def grown(
    checking: Checking,
    *,
    growing: Growing,
) -> Iterator[Grown] | Unkeyed:
    keys, part = growing.keys, growing.part
    grain = checking.units.grain
    match grain:
        case PerRule():
            return ruled(grain, checking=checking, growing=growing)
        case PerMutant():
            return mutated(
                grain,
                checking=checking,
                growing=growing,
                files=files_of(grain, checking=checking, growing=growing),
            )
        case ProjectedPart() as projected:
            inputs = projected
        case PerPart() if grain.paths or grain.reads:
            inputs = command_inputs(checking, grain=grain, growing=growing)
        case _:
            inputs = None
    match inputs:
        case Unnamed():
            return inputs
        case _:
            pass
    match checks_of(checking, reach=reach_of(grain), keys=keys, part=part):
        case Unknown() as unknown:
            return unknown
        case checks:
            files = files_of(grain, checking=checking, growing=growing)
            stored_checks = FrozenList(checks)
            return (
                Grown(
                    scope=named(subject),
                    checks=subject_checks(
                        subject,
                        checks=stored_checks,
                        units=checking.units,
                        tree=keys.tree,
                    ),
                    subject=subject,
                    inputs=inputs,
                )
                for subject in subjects_of(grain, files=files, growing=growing)
            )


def subject_checks(
    subject: Subject,
    *,
    checks: OrderedSequence[Check],
    units: Units,
    tree: FileTree,
) -> OrderedSequence[Check]:
    match subject:
        case InFile(file=file) if units.file_config:
            inputs = FrozenList(
                settings_of(
                    units.file_config,
                    part=Part(path=file.path.parent),
                    tree=tree,
                )
            )
            return FrozenList(
                replace(check, config=check.config + inputs) for check in checks
            )
        case _:
            return checks


@final
@record
class Batch:
    keyed: FrozenOrderedDict[str, FrozenList[Keyed]]
    unknown: FrozenList[str]


def units_of(found: Iterable[Grown]) -> Iterator[Unit]:
    yield from (
        Unit(check=check, subject=each.subject)
        for each in found
        for check in each.checks
    )


def missing_key(
    response: object,
    *,
    inputs: Union | ProjectedPart | None,
) -> str | None:
    match response:
        case str() | AlwaysRuns():
            return None
        case None if inputs is not None:
            return "a declared input could not be read or parsed"
        case None:
            return "librarian returned no key"
        case (
            UnknownName()
            | Unparsed()
            | Unindexed()
            | Untracked()
            | NotADirectory()
            | Unsupported()
        ):
            return str(response)
        case _:
            return (
                f"librarian returned {type(response).__name__} instead of a key"
            )


def keyed_of[V](
    each: Grown,
    *,
    check: str,
    keys: OrderedMapping[Unit, V],
    eligible: OrderedMapping[Unit, Key] = NO_ELIGIBLE,
) -> Keyed | str:
    found = FrozenOrderedDict(
        (unit, keys.get(unit)) for unit in units_of((each,))
    )
    for response in found.values():
        if cause := missing_key(response, inputs=each.inputs):
            return (
                f"{check} [{each.scope}]: {cause};"
                " fix: correct the inputs and refresh librarian"
            )
    complete = all(isinstance(key, str) for key in found.values())
    return Keyed(
        scope=each.scope,
        units=FrozenList(found),
        keys=FrozenOrderedDict(
            (unit, accepted)
            for unit in found
            if complete and (accepted := eligible.get(unit)) is not None
        )
        if all(unit in eligible for unit in found)
        else FrozenOrderedDict(),
        fingerprints=FrozenOrderedDict(
            (unit, Key(key))
            for unit, key in found.items()
            if complete and isinstance(key, str)
        ),
    )


def projected_fingerprint(unit: Unit, *, digest: Key, keys: Keys) -> Key | None:
    snapshot = keys.session
    match unit_reads(unit, reach=declared_reads.Reach(snapshot)):
        case FrozenList() as found:
            pass
        case _:
            return None
    local_subject = Under(directory=snapshot.tree.root)
    reads = FrozenList(
        read
        for read in found
        if isinstance(read, Read) and read.selection != local_subject
    )
    if any(
        unparsed_in(
            read.selection,
            errors=snapshot.syntax_errors,
            tree=snapshot.tree,
            graph=snapshot.graph,
        )
        for read in reads
    ):
        return None
    looked = FrozenList(read for read in found if not isinstance(read, Read))
    return unit_key(
        unit,
        reads=FrozenList((
            digest,
            *read_digests(reads, snapshot=snapshot).values(),
            *lookup_digests(looked, snapshot=snapshot).values(),
        )),
        pins=snapshot.pins,
    )


def command_fingerprints(
    grown: Grown,
    *,
    inputs: Union | ProjectedPart,
    keys: Keys,
) -> OrderedMapping[Unit, Key]:
    match inputs:
        case ProjectedPart():
            digest = value(runtime.run(inputs.digest(), core_limit=1))
            if digest is None:
                return FrozenOrderedDict()
            return FrozenOrderedDict(
                (unit, key)
                for unit in units_of((grown,))
                if (
                    key := projected_fingerprint(unit, digest=digest, keys=keys)
                )
                is not None
            )
        case _:
            pass
    snapshot = keys.session
    if (
        unparsed_in(
            inputs,
            errors=snapshot.syntax_errors,
            tree=snapshot.tree,
            graph=snapshot.graph,
        )
        is not None
    ):
        return FrozenOrderedDict()
    read = Read(selection=inputs, aspect=Aspect.BODY)
    digests = FrozenList(read_digests((read,), snapshot=snapshot).values())
    return FrozenOrderedDict(
        (unit, unit_key(unit, reads=digests, pins=snapshot.pins))
        for unit in units_of((grown,))
    )


def empty_plan(checking: Checking, *, growing: Growing) -> str | None:
    grain = checking.units.grain
    files = FrozenList(files_of(grain, checking=checking, growing=growing))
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


def covered_fingerprint(
    unit: Unit,
    *,
    tests: OrderedSet[Unit] | None,
    keys: OrderedMapping[Unit, UnitKey],
    key_for: UnitKeyer,
    analyzers: AnalyzerInputs,
) -> UnitKey | None:
    if not tests:
        return keys.get(unit)
    reads = FrozenList(keys.get(each) for each in (unit, *tests))
    for read in reads:
        match read:
            case str():
                continue
            case refusal:
                return refusal
    return key_for(
        unit,
        reads=FrozenList(read for read in reads if isinstance(read, str)),
        analyzers=analyzers,
    )


def library_fingerprints(
    planned: OrderedSequence[Grown],
    *,
    keys: Keys,
) -> OrderedMapping[Unit, UnitKey]:
    covered = FrozenOrderedDict(
        (unit, each.tests)
        for each in planned
        if each.tests
        for unit in units_of((each,))
    )
    planned_units = units_of(each for each in planned if each.inputs is None)
    if not covered:
        return keys.analysis.static_unit_keys(planned_units)
    wanted = FrozenOrderedSet(planned_units)
    tests = FrozenOrderedSet(
        test for group in covered.values() for test in group
    )
    found = keys.analysis.static_unit_keys((*wanted, *tests))
    pins = keys.session.pins
    key_for = unit_keyer(pins)
    analyzers = AnalyzerInputs(index=pins.index, indexers=pins.indexers)
    return FrozenOrderedDict(
        (unit, key)
        for unit in wanted
        if (
            key := covered_fingerprint(
                unit,
                tests=covered.get(unit),
                keys=found,
                key_for=key_for,
                analyzers=analyzers,
            )
        )
        is not None
    )


def projected_unit(
    unit: Unit,
    *,
    fingerprint: UnitKey | None,
    tree: FileTree,
) -> Unit | None:
    check = unit.check
    match check.invocation, fingerprint, check.execution:
        case Invocation(arguments=arguments), str() as digest, RunnerProfile(
            recipe=path
        ):
            file = tracked(tree, path=path)
        case _:
            return None
    if file is None:
        return None
    call = Invocation(
        arguments=FrozenList((*arguments, "input-digest", digest))
    )
    return Unit(
        check=replace(check, invocation=call), subject=InFile(file=file)
    )


def can_certify(each: Grown, *, part: Part) -> bool:
    match each.subject:
        case Mutant():
            return False
        case TestCase(case=None):
            return not part.path.parts and all(
                check.tool.name == "pytest" for check in each.checks
            )
        case TestCase() | NamedTest():
            return False
        case _:
            return True


def eligible_keys(
    planned: OrderedSequence[Grown],
    *,
    growing: Growing,
    fingerprints: OrderedMapping[Unit, UnitKey],
) -> OrderedMapping[Unit, Key]:
    if not growing.enforced:
        return NO_ELIGIBLE
    candidates = FrozenOrderedDict(
        (unit, each)
        for each in planned
        if can_certify(each, part=growing.part)
        for unit in units_of((each,))
    )
    approved = growing.keys.unit_keys(candidates, enforced=growing.enforced)
    permitted = FrozenOrderedDict(
        (unit, each)
        for unit, each in candidates.items()
        if isinstance(approved.get(unit), str)
    )
    requests = FrozenOrderedDict(
        (unit, request)
        for unit, each in permitted.items()
        if each.inputs is not None
        and (
            request := projected_unit(
                unit, fingerprint=fingerprints.get(unit), tree=growing.keys.tree
            )
        )
        is not None
    )
    projected = growing.keys.unit_keys(
        requests.values(), enforced=growing.enforced
    )
    ordinary = FrozenOrderedDict(
        (unit, Key(key))
        for unit, each in candidates.items()
        if each.inputs is None and isinstance(key := approved.get(unit), str)
    )
    return ordinary | FrozenOrderedDict(
        (unit, Key(key))
        for unit, request in requests.items()
        if isinstance(key := projected.get(request), str)
    )


def keyed(checkings: Iterable[Checking], *, growing: Growing) -> Batch:
    requested = FrozenList(checkings)
    found = FrozenOrderedDict(
        (checking.check, grown(checking, growing=growing))
        for checking in requested
    )
    known = FrozenOrderedDict(
        (check, FrozenList(each))
        for check, each in found.items()
        if not isinstance(each, Unknown | Unnamed)
    )
    units = FrozenList(each for group in known.values() for each in group)
    keys = library_fingerprints(units, keys=growing.keys)
    declared = FrozenOrderedDict(
        (unit, key)
        for each in units
        if each.inputs is not None
        for unit, key in command_fingerprints(
            each, inputs=each.inputs, keys=growing.keys
        ).items()
    )
    combined = declared | keys
    eligible = eligible_keys(units, growing=growing, fingerprints=combined)
    planned = FrozenOrderedDict(
        (
            check,
            FrozenList(
                keyed_of(each, check=check, keys=combined, eligible=eligible)
                for each in grew
            ),
        )
        for check, grew in known.items()
    )
    return Batch(
        keyed=FrozenOrderedDict(
            (
                check,
                FrozenList(each for each in scopes if isinstance(each, Keyed)),
            )
            for check, scopes in planned.items()
        ),
        unknown=FrozenList((
            *(
                each.line()
                for each in found.values()
                if isinstance(each, Unknown | Unnamed)
            ),
            *(
                each
                for scopes in planned.values()
                for each in scopes
                if isinstance(each, str)
            ),
            *(
                error
                for checking in requested
                if known.get(checking.check) == ()
                and (error := empty_plan(checking, growing=growing)) is not None
            ),
        )),
    )


def agreed[V](keyed: Keyed, *, noted: OrderedMapping[Key, V]) -> Outcome | None:
    found = FrozenList(noted.get(key) for key in keyed.keys.values())
    outcomes = FrozenList(
        each.outcome for each in found if isinstance(each, Observed)
    )
    if not found or len(outcomes) != len(found):
        return None
    return next(
        (each for each in outcomes if isinstance(each, Failed)),
        Passed(),
    )


def standings(
    keyed: OrderedSequence[Keyed],
    *,
    keys: Keys,
) -> Iterator[Standing]:
    ordinary = FrozenOrderedSet(
        key
        for each in keyed
        for unit, key in each.keys.items()
        if not isinstance(unit.subject, TestCase)
    )
    audited = FrozenOrderedSet(
        key
        for each in keyed
        for unit, key in each.keys.items()
        if isinstance(unit.subject, TestCase)
    )
    noted = FrozenOrderedDict.of(
        keys.outcomes(ordinary)
    ) | FrozenOrderedDict.of(keys.pytest.audited_outcomes(audited))
    yield from (
        Standing(keyed=each, outcome=agreed(each, noted=noted))
        for each in keyed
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


def recalled(finding: Finding, *, part: Part) -> values.Finding:
    inside = finding.path.parts[len(part.path.parts) :]
    return values.Finding(
        rule=finding.rule,
        message=finding.message,
        path=PurePosixPath(*inside) if inside else None,
        line=finding.span.start.line if finding.span is not None else None,
    )


def place_of(keyed: Keyed) -> str:
    match next(iter(keyed.units), None):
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
            return FrozenList((str(symbol.id),))


@final
@stateful
class Observing:
    grain: Grain
    verdict: values.Verdict
    ran: FrozenList[Keyed]
    after: FrozenList[Keyed]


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
        case PerRule():
            if finding.path is not None:
                yield rule_scope(
                    finding.rule,
                    path=within(part, path=finding.path),
                )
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
    own = FrozenOrderedSet(place_of(each) for each in ran.ran)
    found = FrozenList(
        (
            finding,
            FrozenList(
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
    return FrozenOrderedDict(
        (place, FrozenList(each for each, where in found if place in where))
        for place in FrozenOrderedSet(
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
    return replace(
        verdict,
        owned=FrozenOrderedDict.of(found),
        passed=FrozenOrderedSet((
            *verdict.passed,
            *(
                place
                for each in ran.ran
                if (place := place_of(each)) not in found
            ),
        )),
    )


def spread(ran: Observing, *, failed: values.Failed) -> values.Verdict:
    match failed:
        case values.Failed(reason=None):
            return replace(ran.verdict, status=values.Failed(reason=UNPLACED))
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
    match FrozenList(stored(each, part=part) for each in findings):
        case [first, *rest]:
            return Failed(first=first, rest=FrozenList(rest))
        case _:
            return Passed()


def settled(
    ran: Observing,
    *,
    part: Part,
    found: OrderedMapping[str, FrozenList[values.Finding]],
) -> Iterator[tuple[Keyed, Outcome | None]]:
    before = FrozenOrderedDict(
        (each.scope, each.fingerprints) for each in ran.ran
    )
    own = FrozenOrderedSet(place_of(each) for each in ran.ran)
    recorded = isinstance(ran.grain, PerCase | PerTest)
    for each in ran.after:
        place = place_of(each)
        unchanged = recorded or before.get(each.scope) == each.fingerprints
        ran_here = place in own and each.scope not in ran.verdict.unrun
        if ran_here and unchanged:
            yield (
                each,
                Passed()
                if place in ran.verdict.passed
                else outcome_of(found.get(place, FrozenList()), part=part),
            )


def observed(
    ran: Observing,
    *,
    keys: Keys,
    part: Part,
) -> OrderedMapping[Keyed, Outcome]:
    found: OrderedMapping[str, FrozenList[values.Finding]]
    match ran.verdict.status:
        case values.Passed() | values.Flaky():
            found = FrozenOrderedDict()
        case values.Failed():
            if not (charges := placed(ran, keys=keys, part=part)):
                return FrozenOrderedDict()
            found = charges
        case values.Skipped():
            return FrozenOrderedDict()
        case _:
            assert_never(ran.verdict.status)
    return FrozenOrderedDict(
        (each, outcome)
        for each, outcome in settled(ran, part=part, found=found)
        if outcome is not None
    )


def observe(
    outcomes: OrderedMapping[Keyed, Outcome],
    *,
    keys: Keys,
    commit: str,
    local: Outcomes | None = None,
) -> Iterator[Key]:
    told = FrozenList(
        (key, Observed(outcome=outcome, commit=Commit(commit)))
        for each, outcome in outcomes.items()
        for unit, key in each.keys.items()
        if not isinstance(unit.subject, TestCase)
    )
    observations = FrozenOrderedDict(told)
    if local is None:
        keys.observe_all(observations)
    else:
        local.put(observations)
    return (key for key, _ in told)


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


def subjects_in(keyed: Iterable[Keyed]) -> Iterator[Subject]:
    for each in keyed:
        if unit := next(iter(each.units), None):
            yield unit.subject


def file_id(subject: Subject, *, part: Part) -> str | None:
    match subject:
        case InFile(file=file):
            return relative_to(part, path=file.path)
        case _:
            return None


def test_scopes(
    keyed: Iterable[Keyed],
    *,
    part: Part,
) -> OrderedMapping[str, ScopeName]:
    return FrozenOrderedDict(
        (found, each.scope)
        for each in keyed
        for subject in subjects_in((each,))
        if (found := test_id(subject, part=part)) is not None
    )


def file_ids(keyed: Iterable[Keyed], *, part: Part) -> OrderedSet[str]:
    return FrozenOrderedSet(
        each
        for subject in subjects_in(keyed)
        if (each := file_id(subject, part=part)) is not None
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
                name=FrozenList(held.id.qualname.parts),
                first=held.span.start.line,
                last=held.span.end.line,
            )
        case _:
            return None


def definitions_in(
    keyed: Iterable[Keyed],
    *,
    part: Part,
) -> Iterator[declaration.Definition]:
    yield from (
        found
        for subject in subjects_in(keyed)
        if (found := definition_of(subject, part=part)) is not None
    )
