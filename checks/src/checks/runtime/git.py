from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

import pygit2
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    ReadableMapping,
    ReadableSequence,
)
from std.result import Err, Ok, Result
lazy from pygit2.enums import FileMode, FileStatus, RepositoryOpenFlag
lazy from std.collections import OrderedMapping

from checks.base.git_index import Entry, GitFailure, Snapshot, path_bytes
from checks.runtime.process import run
lazy from checks.runtime.process import ProcessResult

type Repository = pygit2.Repository
type Sides = ReadableSequence[pygit2.IndexEntry | None]


NAME: Final = "standards"
EMAIL: Final = "checks@standards.invalid"
IDENTITY: Final = FrozenList((
    "-c",
    f"user.name={NAME}",
    "-c",
    f"user.email={EMAIL}",
))
SHEBANG: Final = b"#!/"
EMPTY_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def git(
    environment: ReadableMapping[str, str],
    *arguments: str,
    directory: str,
) -> ProcessResult:
    return run("git", "-C", directory, *IDENTITY, *arguments, env=environment)


def repository(directory: str) -> Result[Repository, GitFailure]:
    try:
        found = pygit2.discover_repository(directory)
        if not found:
            return Err(GitFailure(message=f"no Git repository at {directory}"))
        return Ok(pygit2.Repository(found))
    except pygit2.GitError as failure:
        return Err(GitFailure(message=str(failure)))


def resolved(directory: str, *, revision: str) -> str | None:
    repo = repository(directory)
    if isinstance(repo, Err):
        return None
    try:
        found = repo.value.revparse_single(revision).peel(pygit2.Commit)
    except KeyError, ValueError, pygit2.GitError:
        return None
    return str(found.id)


def shown(directory: str, *, revision: str, path: str) -> bytes | None:
    repo = repository(directory)
    if isinstance(repo, Err):
        return None
    try:
        found = repo.value.revparse_single(f"{revision}:{path}")
    except KeyError, ValueError, pygit2.GitError:
        return None
    return found.data if isinstance(found, pygit2.Blob) else None


def index_paths(index: Iterable[pygit2.IndexEntry]) -> FrozenList[str]:
    return FrozenList(FrozenOrderedSet(str(entry.path) for entry in index))


def listed(repo: Repository) -> FrozenList[str]:
    return index_paths(repo.index)


def top(repo: Repository) -> str:
    return repo.path if repo.is_bare else repo.workdir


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
    return FrozenList(conflicted(index.conflicts))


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
    sides: ReadableSequence[Entry],
) -> FrozenList[Entry]:
    def by_path_and_stage(listed: Entry) -> tuple[bytes, int]:
        return path_bytes(listed.path), listed.stage

    split = FrozenOrderedSet(side.path.as_posix() for side in sides)
    merged = FrozenList(entry(item) for item in index if item.path not in split)
    return FrozenList(
        sorted(
            (*merged, *sides),
            key=by_path_and_stage,
        ),
    )


def untracked_repositories(repo: Repository) -> Iterator[str]:
    yield from (
        path.removesuffix("/")
        for path, status in repo.status(untracked_files="all").items()
        if status == FileStatus.WT_NEW and path.endswith("/")
    )


def commit_of(folder: Path) -> Result[pygit2.Oid, GitFailure]:
    if not (folder / ".git").exists():
        return Err(GitFailure(message=f"no Git repository at {folder}"))
    try:
        inner = pygit2.Repository(str(folder), RepositoryOpenFlag.NO_SEARCH)
    except (pygit2.GitError, OSError) as failure:
        return Err(GitFailure(message=str(failure)))
    return Ok(inner.revparse_single("HEAD").id)


def gitlink(
    folder: Path,
    *,
    path: str,
) -> Result[pygit2.IndexEntry, GitFailure]:
    commit = commit_of(folder)
    if isinstance(commit, Err):
        return Err(commit.error)
    try:
        return Ok(pygit2.IndexEntry(path, commit.value, FileMode.COMMIT))
    except pygit2.GitError as failure:
        return Err(GitFailure(message=str(failure)))


def add_folder(repo: Repository, *, index: pygit2.Index, path: str) -> None:
    folder = Path(repo.workdir, path)
    linked = gitlink(folder, path=path)
    if isinstance(linked, Ok):
        index.add(linked.value)
        return
    names = sorted(
        child.name for child in folder.iterdir() if child.name != ".git"
    )
    for name in names:
        add_path(repo, index=index, path=f"{path}/{name}")


def add_path(repo: Repository, *, index: pygit2.Index, path: str) -> None:
    found = Path(repo.workdir, path)
    if repo.path_is_ignored(path):
        return
    if found.is_dir(follow_symlinks=False):
        add_folder(repo, index=index, path=path)
    else:
        index.add(path)


def add_links(repo: Repository, *, index: pygit2.Index) -> None:
    for path in untracked_repositories(repo):
        add_path(repo, index=index, path=path)


def add_worktree(repo: Repository, *, index: pygit2.Index) -> None:
    try:
        index.add_all()
    except pygit2.GitError:
        add_links(repo, index=index)
        index.add_all()


def prefix_of(root: str, *, directory: str) -> str:
    inside = Path(directory).resolve().relative_to(Path(root).resolve())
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
        for path in FrozenOrderedSet(
            listed.path.as_posix() for listed in tracked
        )
        if repo.path_is_ignored(path)
    )


def snapshot(directory: str) -> Result[Snapshot, GitFailure]:
    found = repository(directory)
    if isinstance(found, Err):
        return Err(found.error)
    repo = found.value
    if repo.is_bare:
        return Err(GitFailure(message=f"{repo.path} has no worktree"))
    root = Path(repo.workdir).as_posix()
    prefix = prefix_of(root, directory=directory)
    index = repo.index
    before = entries(index)
    add_worktree(repo, index=index)
    worktree = entries(index)
    whole = str(index.write_tree())
    return Ok(
        Snapshot(
            root=root,
            prefix=prefix,
            tree=tree_of(repo, whole=whole, worktree=worktree, prefix=prefix),
            index=before,
            worktree=worktree,
            ignored=FrozenList(ignored(repo, tracked=before)),
        ),
    )


def worktree(directory: str) -> Result[Snapshot, GitFailure]:
    try:
        return snapshot(directory)
    except (KeyError, pygit2.GitError) as failure:
        return Err(GitFailure(message=str(failure)))


def headed(blobs: Iterable[tuple[str, bytes]]) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (path, first.decode(errors="replace"))
        for path, data in blobs
        if data.startswith(SHEBANG)
        for first in data.splitlines()[:1]
    )


def shebangs(
    root: str,
    *,
    among: Iterable[Entry],
) -> Result[OrderedMapping[str, str], GitFailure]:
    repo = repository(root)
    if isinstance(repo, Err):
        return Err(repo.error)
    return Ok(
        headed(
            (listed.path.as_posix(), blob.data)
            for listed in among
            for blob in (repo.value.get(listed.blob),)
            if isinstance(blob, pygit2.Blob)
        ),
    )


def scripts(
    root: str,
    *,
    among: Iterable[Entry],
) -> Result[FrozenOrderedSet[str], GitFailure]:
    found = shebangs(root, among=among)
    if isinstance(found, Err):
        return Err(found.error)
    return Ok(FrozenOrderedSet(found.value))


def untracked(folder: str, *, name: str) -> bool:
    found = repository(folder)
    if isinstance(found, Err):
        return False
    repo = found.value
    path = (
        Path(folder, name).resolve().relative_to(Path(repo.workdir).resolve())
    )
    return path.as_posix() not in repo.index


def tracks_modes(root: str) -> bool:
    try:
        return pygit2.Repository(root).config.get_bool("core.filemode")
    except KeyError:
        return True
