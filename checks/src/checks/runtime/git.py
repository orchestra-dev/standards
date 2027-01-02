from functools import partial
from pathlib import Path, PurePath, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

import pygit2
import std.result
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.result import Err, Ok, Result, catching
lazy from librarian.shell.process_environment import ProcessEnvironment
lazy from pygit2.enums import FileMode, FileStatus, RepositoryOpenFlag
lazy from std.collections import OrderedMapping, OrderedSet

from checks.base.git_index import Entry, GitFailure, Snapshot, path_bytes
from checks.runtime.process import run
lazy from checks.runtime.process import ProcessResult

type Repository = pygit2.Repository
type Sides = Iterable[pygit2.IndexEntry | None]


NAME: Final = "standards"
EMAIL: Final = "checks@standards.invalid"
IDENTITY: Final = FrozenList(
    "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}"
)
SHEBANG: Final = b"#!/"
EMPTY_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def git(
    environment: ProcessEnvironment,
    *arguments: str,
    directory: str,
) -> ProcessResult:
    return run("git", "-C", directory, *IDENTITY, *arguments, env=environment)


def failure_of(error: GitFailure | Exception) -> GitFailure:
    match error:
        case GitFailure():
            return error
        case _:
            return GitFailure(message=str(error))


@catching(pygit2.GitError)
def discovered(directory: Path) -> Result[Repository, GitFailure]:
    found = pygit2.discover_repository(directory)
    if not found:
        return Err(GitFailure(message=f"no Git repository at {directory}"))
    return Ok(pygit2.Repository(found))


def repository(directory: Path) -> Result[Repository, GitFailure]:
    return discovered(directory).failing_as(failure_of)


@catching(KeyError, ValueError, pygit2.GitError)
def revision_of(repo: Repository, *, revision: str) -> pygit2.Object:
    return repo.revparse_single(revision)


@catching(KeyError, ValueError, pygit2.GitError)
def commit_named(repo: Repository, *, revision: str) -> str:
    return str(repo.revparse_single(revision).peel(pygit2.Commit).id)


def resolved(directory: Path, *, revision: str) -> str | None:
    match repository(directory):
        case Ok(repo):
            return std.result.value(
                commit_named(repo, revision=revision) | Ok(None)
            )
        case _:
            return None


def shown(directory: Path, *, revision: str, path: PurePath) -> bytes | None:
    match repository(directory):
        case Err():
            return None
        case opened:
            repo = opened.value
    match revision_of(repo, revision=f"{revision}:{path.as_posix()}"):
        case Ok(pygit2.Blob() as found):
            return found.data
        case _:
            return None


def index_paths(
    index: Iterable[pygit2.IndexEntry],
) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet.of(PurePosixPath(item.path) for item in index)


def listed(repo: Repository) -> OrderedSet[PurePosixPath]:
    return index_paths(repo.index)


def top(repo: Repository) -> Path:
    return Path(repo.path if repo.is_bare else repo.workdir)


def origin_of(repo: Repository) -> str:
    urls = (remote.url for remote in repo.remotes if remote.name == "origin")
    return next(urls, None) or repo.path


def has_remote(repo: Repository, *, name: str) -> bool:
    return name in repo.remotes.names()


def entry(item: pygit2.IndexEntry, *, stage: int = 0) -> Entry:
    return Entry(
        path=PurePosixPath(item.path),
        mode=f"{item.mode:06o}",
        blob=str(item.id),
        stage=stage,
    )


def unmerged(index: pygit2.Index) -> FrozenList[Entry]:
    return FrozenList.of(conflicted(index.conflicts))


def conflicted(conflicts: Iterable[Sides] | None) -> Iterator[Entry]:
    yield from (
        entry(side, stage=stage)
        for conflict in conflicts or ()
        for stage, side in enumerate(conflict, start=1)
        if side is not None
    )


def entries(index: pygit2.Index) -> FrozenList[Entry]:
    return staged(index, sides=unmerged(index))


def staged(
    index: Iterable[pygit2.IndexEntry],
    *,
    sides: Iterable[Entry],
) -> FrozenList[Entry]:
    def by_path_and_stage(listed: Entry) -> tuple[bytes, int]:
        return path_bytes(listed.path), listed.stage

    conflicts = FrozenList.of(sides)
    split = FrozenOrderedSet.of(side.path.as_posix() for side in conflicts)
    merged = FrozenList.of(
        entry(item) for item in index if item.path not in split
    )
    return FrozenList.of(
        sorted(
            (*merged, *conflicts),
            key=by_path_and_stage,
        ),
    )


def untracked_repositories(repo: Repository) -> Iterator[PurePosixPath]:
    yield from (
        PurePosixPath(path)
        for path, status in repo.status(untracked_files="all").items()
        if status == FileStatus.WT_NEW and path.endswith("/")
    )


def commit_of(folder: Path) -> Result[pygit2.Oid, GitFailure]:
    if not (folder / ".git").exists():
        return Err(GitFailure(message=f"no Git repository at {folder}"))
    match opened_at(folder):
        case Err(error):
            return Err(failure_of(error))
        case opened:
            return Ok(head_of(opened.value))


@catching(pygit2.GitError, OSError)
def opened_at(folder: Path) -> Repository:
    return pygit2.Repository(folder, RepositoryOpenFlag.NO_SEARCH)


def head_of(repo: Repository) -> pygit2.Oid:
    return repo.revparse_single("HEAD").id


def gitlink(
    folder: Path,
    *,
    path: PurePosixPath,
) -> Result[pygit2.IndexEntry, GitFailure]:
    linked = partial(gitlink_entry, path=path)
    match commit_of(folder):
        case std.result.Ok(commit):
            return linked(commit)
        case failure:
            return std.result.Err(failure.error)


def gitlink_entry(
    commit: pygit2.Oid,
    *,
    path: PurePosixPath,
) -> Result[pygit2.IndexEntry, GitFailure]:
    return linked_entry(commit, path=path).failing_as(failure_of)


@catching(pygit2.GitError)
def linked_entry(
    commit: pygit2.Oid,
    *,
    path: PurePosixPath,
) -> pygit2.IndexEntry:
    return pygit2.IndexEntry(path.as_posix(), commit, FileMode.COMMIT)


def add_folder(
    repo: Repository,
    *,
    index: pygit2.Index,
    path: PurePosixPath,
) -> None:
    folder = Path(repo.workdir) / path
    match gitlink(folder, path=path):
        case Ok(linked):
            index.add(linked)
        case _:
            names = sorted(
                child.name for child in folder.iterdir() if child.name != ".git"
            )
            for name in names:
                add_path(repo, index=index, path=path / name)


def add_path(
    repo: Repository,
    *,
    index: pygit2.Index,
    path: PurePosixPath,
) -> None:
    found = Path(repo.workdir) / path
    serialized = path.as_posix()
    if repo.path_is_ignored(serialized):
        return
    if found.is_dir(follow_symlinks=False):
        add_folder(repo, index=index, path=path)
    else:
        index.add(serialized)


def add_links(repo: Repository, *, index: pygit2.Index) -> None:
    for path in untracked_repositories(repo):
        add_path(repo, index=index, path=path)


@catching(pygit2.GitError)
def added_all(index: pygit2.Index) -> None:
    index.add_all()


def add_worktree(repo: Repository, *, index: pygit2.Index) -> None:
    match added_all(index):
        case Ok():
            return
        case _:
            add_links(repo, index=index)
            index.add_all()


def prefix_of(root: Path, *, directory: Path) -> str:
    inside = directory.resolve().relative_to(root.resolve())
    return "".join(f"{part}/" for part in inside.parts)


def tree_of(
    repo: Repository,
    *,
    whole: str,
    worktree: Iterable[Entry],
    prefix: str,
) -> str:
    if not prefix:
        return whole
    folder = PurePosixPath(prefix)
    if not any(folder in listed.path.parents for listed in worktree):
        return EMPTY_TREE
    return str(repo.revparse_single(f"{whole}:{folder}").id)


def ignored(repo: Repository, *, tracked: Iterable[Entry]) -> Iterator[str]:
    yield from (
        path
        for path in FrozenOrderedSet.of(
            listed.path.as_posix() for listed in tracked
        )
        if repo.path_is_ignored(path)
    )


def snapshot(directory: Path) -> Result[Snapshot, GitFailure]:
    match repository(directory):
        case std.result.Ok(repo):
            return snapshot_of(repo, directory=directory)
        case failure:
            return std.result.Err(failure.error)


def snapshot_of(
    repo: Repository,
    *,
    directory: Path,
) -> Result[Snapshot, GitFailure]:
    if repo.is_bare:
        return Err(GitFailure(message=f"{repo.path} has no worktree"))
    root = Path(repo.workdir)
    match catching(ValueError)(prefix_of)(root, directory=directory):
        case Err():
            return Err(GitFailure(message=f"no Git worktree at {directory}"))
        case found:
            prefix = found.value
    index = repo.index
    before = entries(index)
    add_worktree(repo, index=index)
    worktree = entries(index)
    whole = str(index.write_tree())
    tree = tree_of(repo, whole=whole, worktree=worktree, prefix=prefix)
    ignored_files = FrozenList.of(ignored(repo, tracked=before))
    return Ok(
        Snapshot(
            root=root,
            prefix=prefix,
            tree=tree,
            index=before,
            worktree=worktree,
            ignored=ignored_files,
        ),
    )


def worktree(directory: Path) -> Result[Snapshot, GitFailure]:
    return caught_snapshot(directory).failing_as(failure_of)


snapshot_taken: Final = blocking.step(worktree)


@catching(KeyError, pygit2.GitError)
def caught_snapshot(directory: Path) -> Result[Snapshot, GitFailure]:
    return snapshot(directory)


def headed(
    blobs: Iterable[tuple[PurePosixPath, bytes]],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict.of_pairs(
        (path, first.decode(errors="replace"))
        for path, data in blobs
        if data.startswith(SHEBANG)
        for first in data.splitlines()[:1]
    )


@std.result.do
def shebangs(
    root: Path,
    *,
    among: Iterable[Entry],
) -> std.result.Steps[OrderedMapping[PurePosixPath, str], GitFailure]:
    repo = yield from repository(root)
    return repository_shebangs(repo, among=among)


def repository_shebangs(
    repo: Repository,
    *,
    among: Iterable[Entry],
) -> OrderedMapping[PurePosixPath, str]:
    return headed(
        (listed.path, blob.data)
        for listed in among
        for blob in (repo.get(listed.blob),)
        if isinstance(blob, pygit2.Blob)
    )


@std.result.do
def scripts(
    root: Path,
    *,
    among: Iterable[Entry],
) -> std.result.Steps[FrozenOrderedSet[PurePosixPath], GitFailure]:
    found = yield from shebangs(root, among=among)
    return FrozenOrderedSet[PurePosixPath].of(found)


def untracked(folder: Path, *, name: PurePath) -> bool:
    match repository(folder):
        case Err():
            return False
        case found:
            repo = found.value
            path = (folder / name).resolve()
            root = top(repo).resolve()
            return (
                path.is_relative_to(root)
                and path.relative_to(root).as_posix() not in repo.index
            )


@catching(KeyError)
def file_mode_setting(root: Path) -> bool:
    return pygit2.Repository(root).config.get_bool("core.filemode")


def tracks_modes(root: Path) -> bool:
    match file_mode_setting(root):
        case Ok(tracked):
            return tracked
        case _:
            return True
