from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import Path

from std.collections import FrozenList, FrozenOrderedSet
from std.record import amend, record, to
from std.result import Ok, Result


@final
@record
class File:
    path: PurePosixPath
    blob: str

    @property
    def mode(self) -> str:
        mode, _, _ = self.blob.partition(" ")
        return mode


@final
@record
class Entry:
    path: PurePosixPath
    mode: str
    blob: str
    stage: int = 0


@final
@record
class Snapshot:
    root: Path
    prefix: str
    tree: str
    index: FrozenList[Entry]
    worktree: FrozenList[Entry]
    ignored: FrozenList[str]


@final
@record
class GitFailure:
    message: str


type Taken = Result[Snapshot, GitFailure]


def path_bytes(path: PurePosixPath) -> bytes:
    return path.as_posix().encode(errors="surrogateescape")


def project_ignored(taken: Snapshot) -> Iterator[str]:
    return (
        path.removeprefix(taken.prefix)
        for path in taken.ignored
        if path.startswith(taken.prefix)
    )


def project(taken: Snapshot) -> Iterator[Entry]:
    folder = PurePosixPath(taken.prefix)
    return (
        amend(entry, to(Entry, path=entry.path.relative_to(folder)))
        for entry in taken.worktree
        if folder in entry.path.parents
    )


def hidden_from_status(listing: str) -> bool:
    return any(
        line[:1].islower() or line.startswith("S ")
        for line in listing.splitlines()
    )


def tracked(taken: Snapshot) -> Snapshot:
    paths = FrozenOrderedSet.of(entry.path for entry in taken.index)
    return amend(
        taken,
        to(
            Snapshot,
            worktree=FrozenList.of(
                entry for entry in taken.worktree if entry.path in paths
            ),
        ),
    )


def project_entries(taken: Taken) -> FrozenList[Entry]:
    return (
        FrozenList.of(project(taken.value))
        if isinstance(taken, Ok)
        else FrozenList()
    )


def matching(
    paths: Iterable[PurePosixPath],
    *,
    globs: Iterable[str],
) -> Iterator[PurePosixPath]:
    patterns = FrozenList.of(globs)
    return (
        path
        for path in paths
        if any(fnmatchcase(path.as_posix(), glob) for glob in patterns)
    )


def listed(taken: Taken, *, globs: Iterable[str]) -> FrozenList[PurePosixPath]:
    return FrozenList.of(
        matching((entry.path for entry in project_entries(taken)), globs=globs)
    )
