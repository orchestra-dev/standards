from dataclasses import field
from pathlib import PurePosixPath
from typing import Final, Protocol, final, override
lazy from collections.abc import Callable

from std.collections import FrozenList, FrozenOrderedDict
from std.record import error, record
lazy from std.collections import OrderedSequence

from checks.plan.units import PART
from checks.plan.verdicts import NOT_STARTED
lazy from checks.base.collections import ReadableSequence
lazy from checks.base.git_index import Taken
lazy from checks.base.mutation import PlanMutations
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.sides import Files, Language, Side
lazy from checks.base.values import Verdict
lazy from checks.plan.units import Units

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
@record
class Whole:
    run: WholeStep


@final
@record
class Definition:
    scope: str
    path: str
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
@record
class PerDefinition:
    run: DefinitionStep
    exact_mutations: bool = False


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
    merged: bool = False
    output: str | None = None


@final
@record
class Finished:
    status: int
    stdout: bytes = b""
    stderr: bytes = b""


@final
@record
class Tools:
    run: Launch
    locate: Locate


def unlocated(_lookup: ProgramLookup) -> None:
    return None


NO_TOOLS: Final = Tools(
    run=lambda _: Finished(status=NOT_STARTED),
    locate=unlocated,
)


@final
@record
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
    module: str
    qualname: str


@final
@record
class Rule[Judge]:
    judge: Judge
    units: Units = PART
    side: Side | None = None
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    shipped: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class Check:
    name: str
    run: Command | Step | Whole | PerDefinition | Verdict
    checkers: OrderedSequence[Checker]
    units: Units = PART
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    toolchain: bool = False
    shipped: FrozenList[str] = field(default_factory=FrozenList)
    side: Side | None = None
    parallel: bool = False
    measure: bool = False
    fix: Command | Whole | None = None
