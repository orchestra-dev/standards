from dataclasses import field
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, Protocol, final, override
lazy from collections.abc import Callable

from std.collections import FrozenList, FrozenOrderedDict, ReadableSequence
from std.record import error, record, stateful
lazy from std.collections import OrderedSequence

from checks.base.values import ScopeName
from checks.plan.units import PART
from checks.plan.verdicts import NOT_STARTED
lazy from checks.base.git_index import Taken
lazy from checks.base.modules import ModuleName
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.sides import Files, Language, Side
lazy from checks.base.values import Verdict
lazy from checks.plan.units import Units


class MutationPrecision(Enum):
    SCOPED = auto()
    EXACT = auto()


@final
@record
class SeparateStreams: ...


@final
@record
class MergedStreams: ...


type OutputStreams = SeparateStreams | MergedStreams

SEPARATE_STREAMS: Final = SeparateStreams()


class Toolchain(Enum):
    SYSTEM = auto()
    PINNED = auto()


class JobAllocation(Enum):
    SINGLE = auto()
    SHARED = auto()


class Timing(Enum):
    NORMAL = auto()
    REPORT = auto()


type Launch = Callable[[Invocation], Finished]
type Locate = Callable[[ProgramLookup], str | None]
type WholeStep = Callable[[Context], Verdict]


@final
@error
class UnreadableError(Exception):
    path: str
    cause: UnicodeDecodeError

    @override
    def __str__(self) -> str:
        return f"{self.path} is not UTF-8: {self.cause.reason} at byte {self.cause.start}"


class Step(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        selected: ReadableSequence[str],
    ) -> Verdict: ...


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
        definitions: ReadableSequence[Definition],
    ) -> Verdict: ...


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
    stdin: bytes | None = None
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


def unlocated(_lookup: ProgramLookup) -> None:
    return None


def unlaunched(_invocation: Invocation) -> Finished:
    return Finished(status=NOT_STARTED)


NO_TOOLS: Final = Tools(run=unlaunched, locate=unlocated)


@final
@stateful
class Context:
    project: str
    standards: str
    pins: Pins
    snapshot: Taken
    logs: str
    jobs: int = 1
    tools: Tools = NO_TOOLS
    plan_mutations: PlanMutations | None = None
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
    if PurePosixPath(program).name == program:
        return program
    return str(PurePosixPath(command.cwd, program))


@final
@record
class Checker:
    module: ModuleName
    qualname: str


@final
@stateful
class Rule[Judge]:
    judge: Judge
    units: Units = PART
    side: Side | None = None
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    shipped: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class CheckOptions:
    toolchain: Toolchain = Toolchain.SYSTEM
    jobs: JobAllocation = JobAllocation.SINGLE
    timing: Timing = Timing.NORMAL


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
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Check):
            return self._bindings() == other._bindings()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._bindings())
