from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Ok, Result

lazy from checks.base.collections import ReadableSequence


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
    root: str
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


def project_ignored(taken: Snapshot) -> FrozenList[str]:
    return FrozenList(
        path.removeprefix(taken.prefix)
        for path in taken.ignored
        if path.startswith(taken.prefix)
    )


def project(taken: Snapshot) -> FrozenList[Entry]:
    folder = PurePosixPath(taken.prefix)
    return FrozenList(
        replace(entry, path=entry.path.relative_to(folder))
        for entry in taken.worktree
        if folder in entry.path.parents
    )


def tracked(taken: Snapshot) -> Snapshot:
    paths = FrozenOrderedSet(entry.path for entry in taken.index)
    return replace(
        taken,
        worktree=FrozenList(
            entry for entry in taken.worktree if entry.path in paths
        ),
    )


def project_entries(taken: Taken) -> FrozenList[Entry]:
    return project(taken.value) if isinstance(taken, Ok) else FrozenList()


def matching(
    paths: Iterable[str], *, globs: ReadableSequence[str]
) -> FrozenList[str]:
    return FrozenList(
        path for path in paths if any(fnmatchcase(path, glob) for glob in globs)
    )


def listed(taken: Taken, *, globs: ReadableSequence[str]) -> FrozenList[str]:
    return matching(
        FrozenList(entry.path.as_posix() for entry in project_entries(taken)),
        globs=globs,
    )
