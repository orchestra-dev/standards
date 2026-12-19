from contextlib import contextmanager, suppress
from signal import ITIMER_REAL, SIGALRM, setitimer, signal
from typing import assert_never, final, override
lazy from collections.abc import Generator, Iterator

from psutil import AccessDenied, Error, NoSuchProcess, Process
from std.collections import FrozenList
from std.record import error
from std.result import Err, Ok, catching


@final
@error
class OverBudgetError(Exception):
    ended: FrozenList[int]

    @override
    def __str__(self) -> str:
        return f"over budget; ended {len(self.ended)} processes"


@catching(Error, OSError)
def killed_descendants() -> Iterator[int]:
    children = Process().children(recursive=True)
    for child in reversed(children):
        with suppress(NoSuchProcess, AccessDenied):
            child.kill()
    return (child.pid for child in children)


def ended(*_: object) -> None:
    match result := killed_descendants():
        case Ok(pids):
            raise OverBudgetError(ended=FrozenList(pids))
        case Err(failure):
            raise OverBudgetError(ended=FrozenList()) from failure
        case _:
            assert_never(result)


@contextmanager
def bounded(seconds: float) -> Generator[None]:
    previous = signal(SIGALRM, ended)
    _ = setitimer(ITIMER_REAL, seconds)
    try:
        yield
    finally:
        _ = setitimer(ITIMER_REAL, 0)
        _ = signal(SIGALRM, previous)
