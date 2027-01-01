from functools import partial
from pathlib import Path, PurePosixPath
lazy from collections.abc import Callable, Iterable

import std.files
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.effect import Effect, collected, effect
from std.result import Err, Ok, Result, raised, value
from std.schema import Malformed


def regular_kind(kind: std.files.FileKind | OSError) -> bool:
    return kind is std.files.FileKind.REGULAR


def regular(path: Path) -> Effect[bool]:
    return (path >> std.files.file_kind).merged() >> regular_kind


@effect
async def read_regular(path: Path) -> Result[bytes | None, OSError]:
    return (
        await (path >> std.files.read(bytes))
        if value(await regular(path))
        else Ok(None)
    )


@effect
async def canonical(path: Path) -> Ok[Path]:
    return Ok(raised(await (path >> std.files.resolved_path)))


@blocking.step(catching=OSError)
def symlinked(link: Path, *, to: Path, directory: bool = False) -> None:
    link.symlink_to(to, target_is_directory=directory)


def scanned_paths(scan: Callable[[], Iterable[Path]]) -> FrozenList[Path]:
    paths = scan()
    return FrozenList(sorted(paths))


def sorted_paths(
    scan: Callable[[], Iterable[Path]],
) -> Effect[FrozenList[Path]]:
    return blocking.call(partial(scanned_paths, scan))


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
        (patched >> std.files.write(bytes, mode="replace") >> root / path)
        for path, patched in changes.items()
        if originals.get(path) != patched
    ).failing_as(write_problem)
