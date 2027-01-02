from contextlib import contextmanager, suppress
from functools import partial
from signal import ITIMER_REAL, SIGALRM, setitimer, signal
from typing import Protocol, assert_never
lazy from collections.abc import Callable, Generator, Iterator

from psutil import AccessDenied, Error, NoSuchProcess, Process
from std.collections import FrozenList
from std.result import Err, Ok, catching
lazy from std.collections import OrderedSequence

from checks.plan.budget import CheckTimeoutError


class Child(Protocol):
    @property
    def pid(self) -> int: ...

    def kill(self) -> None: ...


type Descendants = Callable[[], OrderedSequence[Child]]


@catching(Error, OSError)
def killed_descendants(*, find: Descendants | None = None) -> Iterator[int]:
    children = (
        find() if find is not None else Process().children(recursive=True)
    )
    for child in reversed(children):
        with suppress(NoSuchProcess, AccessDenied):
            child.kill()
    return (child.pid for child in children)


def ended(*_: object, find: Descendants | None) -> None:
    match result := killed_descendants(find=find):
        case Ok(pids):
            raise CheckTimeoutError(ended=FrozenList.of(pids))
        case Err(failure):
            raise CheckTimeoutError(ended=FrozenList()) from failure
        case _:
            assert_never(result)


@contextmanager
def bounded(
    seconds: float,
    *,
    find: Descendants | None = None,
) -> Generator[None]:
    previous = signal(SIGALRM, partial(ended, find=find))
    _ = setitimer(ITIMER_REAL, seconds)
    try:
        yield
    finally:
        _ = setitimer(ITIMER_REAL, 0)
        _ = signal(SIGALRM, previous)
