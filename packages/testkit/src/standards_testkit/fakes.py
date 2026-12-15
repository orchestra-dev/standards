from typing import Final, NamedTuple, final
lazy from collections.abc import Iterable
lazy from pathlib import PurePath

from checks.base.values import ScopeName
from checks.plan.declaration import Check, Command
from checks.plan.selection import Selection
from std.collections import FrozenList
from std.record import record
lazy from checks.plan.declaration import ProgramLookup
lazy from checks.runtime.stream import CheckLine, RunResult

ABSENT: Final = "no-such-program-of-checks"
UNPROVEN: Final = " subjects unproven, first "


PASS: Final = Command(argv=FrozenList(("pass",)))


@final
class Spy[T]:
    __slots__: tuple[str, ...] = ("recorded",)

    def __init__(self) -> None:
        self.recorded = FrozenList[T]()

    def record(self, item: T) -> None:
        self.recorded += (item,)

    def seen(self) -> FrozenList[T]:
        return self.recorded


class Status(NamedTuple):
    check: str
    scope: ScopeName
    status: str


@final
@record
class Told:
    checks: FrozenList[CheckLine]
    run: RunResult
    status: int
    stderr: str

    def of(self, name: str) -> FrozenList[CheckLine]:
        return FrozenList(told for told in self.checks if told.check == name)

    def statuses(self) -> FrozenList[Status]:
        return FrozenList(
            Status(told.check, told.scope, told.status) for told in self.checks
        )

    def missing(self) -> FrozenList[str]:
        return FrozenList(
            check
            for line in self.stderr.splitlines()
            for check, _, rest in (line.partition(": "),)
            if UNPROVEN in rest
        )


def installed(lookup: ProgramLookup) -> str | None:
    return None if lookup.program == ABSENT else lookup.program


def check(name: str, *, command: Command = PASS) -> Check:
    return Check(name=name, run=command, checkers=FrozenList())


def edited(argv: Iterable[str]) -> FrozenList[str]:
    program, *arguments = argv
    return FrozenList(arguments if program == "edit" else ())


def chosen(selection: Selection | None) -> Selection:
    return selection or Selection()


def path_of(path: PurePath | str | None) -> str:
    return str(path or "")
