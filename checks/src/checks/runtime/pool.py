import os
from contextlib import contextmanager
from fcntl import LOCK_EX, LOCK_NB, flock
from itertools import chain, islice
from os import O_CREAT, O_RDWR, close, process_cpu_count
from time import sleep
from typing import Final
lazy from collections.abc import Callable, Generator, Iterable
lazy from pathlib import Path

from std.collections import FrozenList
from std.result import Err, catching
lazy from std.collections import OrderedMapping

from checks.runtime.cache import cache_root

FOLDER: Final = "slots"
PAUSE: Final = 0.1


def slots(environment: OrderedMapping[str, str]) -> Path:
    return cache_root(environment) / FOLDER


def cores() -> int:
    return process_cpu_count() or 1


def held(path: Path) -> FrozenList[int]:
    descriptor = os.open(path, O_RDWR | O_CREAT, 0o600)
    match locked(descriptor):
        case Err():
            close(descriptor)
            return FrozenList()
        case _:
            return FrozenList((descriptor,))


@catching(BlockingIOError)
def locked(descriptor: int) -> None:
    flock(descriptor, LOCK_EX | LOCK_NB)


def taken(paths: Iterable[Path], *, wanted: int) -> FrozenList[int]:
    return FrozenList(
        islice(chain.from_iterable(held(path) for path in paths), wanted),
    )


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
    while not (descriptors := taken(paths, wanted=limit)) and not owned:
        _ = pause(PAUSE)
    try:
        yield owned + len(descriptors)
    finally:
        for descriptor in descriptors:
            close(descriptor)
