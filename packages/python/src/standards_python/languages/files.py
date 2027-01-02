from glob import glob
from pathlib import Path, PurePosixPath
from typing import Final, Never
lazy from collections.abc import Iterable

import std.files
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.effect import Effect, Steps, collected, do, effect
from std.result import Err, Ok, Result, raised, value
from std.schema import Malformed


def regular_kind(kind: std.files.FileKind | OSError) -> bool:
    return kind is std.files.FileKind.REGULAR


def regular(path: Path) -> Effect[bool]:
    return (path >> std.files.file_kind).merged() >> regular_kind


@effect
async def read_regular(path: Path) -> Result[bytes | None, OSError]:
    return (
        await (path >> std.files.read)
        if value(await regular(path))
        else Ok(None)
    )


@effect
async def canonical(path: Path) -> Ok[Path]:
    return Ok(raised(await (path >> std.files.resolved_path)))


symlinked: Final = blocking.step(catching=OSError)(Path.symlink_to)


matches: Final = blocking.step(glob)


@do
def sorted_matches(
    folder: Path,
    *,
    pattern: str,
) -> Steps[FrozenList[Path], Never]:
    names = yield from (
        pattern >> matches(root_dir=folder, include_hidden=True)
    )
    return FrozenList.of(folder / name for name in sorted(names))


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
                FrozenOrderedDict.of_pairs(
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
) -> Effect[FrozenList[bytes], Malformed]:
    return collected(
        (patched >> std.files.File(root / path))
        for path, patched in changes.items()
        if originals.get(path) != patched
    ).failing_as(write_problem)
