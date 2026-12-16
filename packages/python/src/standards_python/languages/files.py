from functools import partial
from pathlib import Path
lazy from collections.abc import Callable, Iterable

from std.collections import FrozenList
from std.effect import Effect, effect, threaded
from std.files import read_bytes
from std.result import Ok, Result, value


def regular(path: Path) -> Effect[bool]:
    return threaded(path.is_file)


@effect
async def read_regular(path: Path) -> Result[bytes | None, OSError]:
    return await read_bytes(path) if value(await regular(path)) else Ok(None)


def canonical(path: Path) -> Effect[Path]:
    return threaded(path.resolve)


def scanned_paths(scan: Callable[[], Iterable[Path]]) -> FrozenList[Path]:
    return FrozenList(sorted(scan()))


def sorted_paths(
    scan: Callable[[], Iterable[Path]],
) -> Effect[FrozenList[Path]]:
    return threaded(partial(scanned_paths, scan))


def source_text(contents: bytes) -> str:
    return contents.decode().replace("\r\n", "\n").replace("\r", "\n")
