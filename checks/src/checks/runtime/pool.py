import os
from contextlib import ExitStack, contextmanager
from fcntl import LOCK_EX, LOCK_NB, flock
from itertools import islice
from os import O_CREAT, O_RDWR, close, process_cpu_count
from time import sleep
from typing import Final
lazy from collections.abc import Callable, Generator, Iterable
lazy from pathlib import Path

from std.collections import FrozenList
from std.result import Ok, catching
lazy from std.collections import OrderedMapping

from checks.runtime.cache import cache_root

FOLDER: Final = "slots"
PAUSE: Final = 0.1


def slots(environment: OrderedMapping[str, str]) -> Path:
    return cache_root(environment) / FOLDER


def cores() -> int:
    return process_cpu_count() or 1


@contextmanager
def held(path: Path) -> Generator[int]:
    descriptor = os.open(path, O_RDWR | O_CREAT, 0o600)
    try:
        flock(descriptor, LOCK_EX | LOCK_NB)
        yield descriptor
    finally:
        close(descriptor)


@catching(BlockingIOError)
def locked(path: Path, *, stack: ExitStack) -> int:
    return stack.enter_context(held(path))


def taken(paths: Iterable[Path], *, wanted: int, stack: ExitStack) -> int:
    available = (
        entry.value
        for path in paths
        if isinstance(entry := locked(path, stack=stack), Ok)
    )
    return sum(1 for _ in islice(available, wanted))


@contextmanager
def granted(
    folder: Path,
    *,
    wanted: int | None = None,
    owned: int = 0,
    size: int | None = None,
    pause: Callable[[float], object] = sleep,
) -> Generator[int]:
    count = size or cores()
    folder.mkdir(parents=True, exist_ok=True)
    paths = FrozenList(folder / str(index) for index in range(count))
    limit = min(wanted or count, count) - owned
    with ExitStack() as stack:
        while (
            not (extra := taken(paths, wanted=limit, stack=stack)) and not owned
        ):
            _ = pause(PAUSE)
        yield owned + extra
