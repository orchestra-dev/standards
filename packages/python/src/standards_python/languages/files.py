from functools import partial
from pathlib import Path, PurePosixPath
lazy from collections.abc import Callable, Iterable

from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.effect import Effect, collected, effect, threaded
from std.files import read_bytes, write_bytes
from std.result import Err, Ok, Result, value
from std.schema import Malformed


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


@effect
async def read_source(
    root: Path,
    path: PurePosixPath,
) -> Result[tuple[PurePosixPath, bytes | None], OSError]:
    match await read_regular(root / path):
        case Err(error):
            return Err(error)
        case result:
            return Ok((path, result.value))


@effect
async def read_sources(
    root: Path,
    *,
    files: Iterable[PurePosixPath],
) -> Result[FrozenOrderedDict[PurePosixPath, bytes], Malformed]:
    match await collected(read_source(root, path) for path in files):
        case Err(error):
            return Err(Malformed(message=str(error)))
        case read:
            return Ok(
                FrozenOrderedDict(
                    (path, text)
                    for path, text in read.value
                    if text is not None
                )
            )


def write_problem(error: OSError) -> Malformed:
    return Malformed(message=str(error))


def write_changes(
    root: Path,
    *,
    originals: OrderedMapping[PurePosixPath, bytes],
    changes: OrderedMapping[PurePosixPath, bytes],
) -> Effect[FrozenList[None], Malformed]:
    return collected(
        write_bytes(root / path, patched, mode="replace")
        for path, patched in changes.items()
        if originals.get(path) != patched
    ).failing_as(write_problem)
