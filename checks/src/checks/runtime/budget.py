from contextlib import contextmanager, suppress
from os import getpid, kill
from signal import ITIMER_REAL, SIGALRM, SIGKILL, setitimer, signal
from typing import final, override
lazy from collections.abc import Generator, Iterable

from std.collections import FrozenList
from std.record import error

from checks.plan.budget import descendants, parents_of
from checks.runtime.process import run


@final
@error
class OverBudgetError(Exception):
    ended: FrozenList[int]

    @override
    def __str__(self) -> str:
        return f"over budget; ended {len(self.ended)} processes"


def family() -> FrozenList[int]:
    table = run("ps", "-e", "-o", "pid=", "-o", "ppid=").stdout
    return FrozenList(descendants(parents_of(table), root=getpid()))


def killed(pids: Iterable[int]) -> None:
    for pid in pids:
        with suppress(ProcessLookupError, PermissionError):
            kill(pid, SIGKILL)


def ended(*_: object) -> None:
    members = family()
    killed(members)
    raise OverBudgetError(ended=members)


@contextmanager
def bounded(seconds: float) -> Generator[None]:
    previous = signal(SIGALRM, ended)
    _ = setitimer(ITIMER_REAL, seconds)
    try:
        yield
    finally:
        _ = setitimer(ITIMER_REAL, 0)
        _ = signal(SIGALRM, previous)
