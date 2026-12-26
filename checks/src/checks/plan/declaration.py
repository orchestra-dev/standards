from dataclasses import field
from enum import Enum, auto
from pathlib import PurePath, PurePosixPath
from typing import Final, Literal, Never, Protocol, final, override
lazy from collections.abc import Callable
lazy from pathlib import Path

from librarian.core.verification import ScopeName
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import settled
from std.record import record, stateful
from std.result import Ok
lazy from librarian.core.hermetic import ProcessProfile, TreeRun, Unrunnable
lazy from librarian.core.verification import LocalBinding, LocalCheck
lazy from librarian.shell.interfaces.digests import DirectoryReads
lazy from std.collections import OrderedSequence
lazy from std.effect import Effect, Scope

from checks.plan.units import PART
from checks.plan.verdicts import NOT_STARTED
lazy from checks.base.git_index import Taken
lazy from checks.base.modules import ModuleName
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.sides import Files, Language, Side
lazy from checks.base.values import Verdict
lazy from checks.plan.units import Units

type CommandMode = Literal["run", "verify", "mutate"]
type Mode = CommandMode | Literal["queue"]


class MutationPrecision(Enum):
    SCOPED = auto()
    EXACT = auto()


@final
@record
class SeparateStreams:
    stdin: bytes | None = None


@final
@record
class MergedStreams: ...


type OutputStreams = SeparateStreams | MergedStreams

SEPARATE_STREAMS: Final = SeparateStreams()


class Toolchain(Enum):
    SYSTEM = auto()
    PINNED = auto()


class Workspace(Enum):
    CHECKOUT = auto()
    TRACKED_TREE = auto()


class JobAllocation(Enum):
    SINGLE = auto()
    SHARED = auto()


class Launch(Protocol):
    @staticmethod
    def __call__(invocation: Invocation, /) -> Effect[Finished]: ...


type Locate = Callable[[ProgramLookup], str | None]
type CheckWork = Effect[Verdict, Never, Scope]
type WholeStep = Callable[[Context], CheckWork]


class Step(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        selected: OrderedSequence[str],
    ) -> CheckWork: ...


@final
@stateful
class Whole:
    run: WholeStep

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Whole):
            return self.run == other.run
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self.run)


@final
@record
class Definition:
    scope: ScopeName
    path: PurePosixPath
    name: FrozenList[str]
    first: int
    last: int

    def dotted(self) -> str:
        return ".".join(self.name)

    def lines(self) -> int:
        return self.last - self.first + 1


class DefinitionStep(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        definitions: OrderedSequence[Definition],
    ) -> CheckWork: ...


@final
@stateful
class PerDefinition:
    run: DefinitionStep
    mutation_selection: MutationPrecision = MutationPrecision.SCOPED


@final
@record
class ProgramLookup:
    program: str
    environment: FrozenOrderedDict[str, str]


@final
@record
class Invocation:
    argv: FrozenList[str]
    cwd: str
    env: FrozenOrderedDict[str, str]
    streams: OutputStreams = SEPARATE_STREAMS
    output: str | None = None


@final
@record
class Finished:
    status: int
    stdout: bytes = b""
    stderr: bytes = b""


@final
@stateful
class Tools:
    run: Launch
    locate: Locate
    system_root: PurePosixPath = PurePosixPath("/")


def unlocated(_lookup: ProgramLookup) -> None:
    return None


def unlaunched(_invocation: Invocation) -> Effect[Finished]:
    return settled(Ok(Finished(status=NOT_STARTED)))


NO_TOOLS: Final = Tools(run=unlaunched, locate=unlocated)


@final
@stateful
class Context:
    project: Path
    standards: Path
    pins: Pins
    snapshot: Taken
    logs: Path
    jobs: int = 1
    tools: Tools = NO_TOOLS
    plan_mutations: PlanMutations | None = None
    test_tree: TreeRun | Unrunnable | None = None
    audit_pytest: Launch | None = None
    local: LocalCheck | None = None
    process: ProcessProfile | None = None
    directories: DirectoryReads | None = None
    test_environment: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict,
    )
    environment: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict,
    )
    languages: FrozenOrderedDict[Language, Files] = field(
        default_factory=FrozenOrderedDict,
    )


@final
@record
class Command:
    argv: FrozenList[str]
    env: FrozenOrderedDict[str, str] = field(default_factory=FrozenOrderedDict)
    cwd: str = "."


def program_path(command: Command) -> str:
    program, *_ = command.argv
    if PurePath(program).name == program:
        return program
    return str(PurePath(command.cwd) / program)


@final
@record
class Checker:
    module: ModuleName
    qualname: str


class ValidateCheck(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        selected: OrderedSequence[str],
    ) -> Effect[LocalBinding | None]: ...


class ValidateFiles(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        files: OrderedSequence[PurePosixPath],
    ) -> LocalBinding | None: ...


@final
@stateful
class Rule[Judge]:
    judge: Judge
    validate: ValidateFiles | None = None
    units: Units = PART
    side: Side | None = None
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    shipped: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class CheckOptions:
    toolchain: Toolchain = Toolchain.SYSTEM
    jobs: JobAllocation = JobAllocation.SINGLE
    workspace: Workspace = Workspace.CHECKOUT


class RuleUse(Enum):
    NONE = auto()
    DEFINITIONS = auto()
    SCAN = auto()


@final
@record
class AdapterSource:
    root: Path
    catalogs: FrozenList[Path]


@final
@record
class GuidanceSources:
    sources: FrozenList[AdapterSource | None]


@final
@stateful
class Check:
    name: str
    run: Command | Step | Whole | PerDefinition | Verdict
    checkers: OrderedSequence[Checker]
    units: Units = PART
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    options: CheckOptions = CheckOptions()
    shipped: FrozenList[str] = field(default_factory=FrozenList)
    side: Side | None = None
    fix: Command | Whole | None = None
    validate: ValidateCheck | None = None
    rule_use: RuleUse | GuidanceSources = RuleUse.NONE

    def _bindings(self) -> FrozenList[object]:
        return FrozenList((
            self.name,
            self.run,
            self.checkers,
            self.units,
            self.tools,
            self.options,
            self.shipped,
            self.side,
            self.fix,
            self.validate,
            self.rule_use,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Check):
            return self._bindings() == other._bindings()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._bindings())
