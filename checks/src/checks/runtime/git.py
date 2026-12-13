import re
from itertools import groupby
from pathlib import Path
from time import monotonic, sleep, time
from typing import Final, final
lazy from collections.abc import Container, Iterable, Mapping, Sequence

import pygit2
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result
lazy from pygit2.enums import FileMode, FileStatus, RepositoryOpenFlag

from checks.base.git_index import Entry, GitFailure, Snapshot, path_bytes
from checks.runtime.process import run
lazy from checks.runtime.process import ProcessResult

type Repository = pygit2.Repository
type Sides = Sequence[pygit2.IndexEntry | None]


NAME: Final = "standards"
EMAIL: Final = "checks@standards.invalid"
IDENTITY: Final = FrozenList((
    "-c",
    f"user.name={NAME}",
    "-c",
    f"user.email={EMAIL}",
))
OID: Final = re.compile(r"[0-9a-f]{40}")
SWAP_PATIENCE: Final = 30.0
FIRST_PAUSE: Final = 0.001
LONGEST_PAUSE: Final = 0.1
LOCK_SETTLED: Final = 2.0
PROCESSES: Final = Path("/proc")
PROCESSES_OPEN: Final = PROCESSES / "self/fd"
FAN: Final = 2
SHEBANG: Final = b"#!/"
EMPTY_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def git(
    environment: Mapping[str, str], *arguments: str, directory: str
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


def first_parent(repo: Repository) -> pygit2.Commit | None:
    try:
        head = repo.head.peel(pygit2.Commit)
    except pygit2.GitError:
        return None
    return next(iter(head.parents), None)


def changed_since(
    repo: Repository, *, commit: pygit2.Commit
) -> FrozenOrderedSet[str]:
    head = repo.head.peel(pygit2.Commit)
    return FrozenOrderedSet(
        path
        for delta in commit.tree.diff_to_tree(head.tree).deltas
        for path in (delta.old_file.path, delta.new_file.path)
    )


def blob_at(commit: pygit2.Commit, *, path: str) -> bytes | None:
    try:
        found = commit.tree / path
    except KeyError:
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


def paths(tree: pygit2.Tree, *, prefix: str = "") -> FrozenList[str]:
    return FrozenList(
        path
        for entry in tree
        for path in (
            paths(entry, prefix=f"{prefix}{entry.name}")
            if isinstance(entry, pygit2.Tree)
            else (f"{prefix}{entry.name}",)
        )
    )


def annotated(repo: Repository, *, ref: str) -> FrozenList[str] | None:
    try:
        tree = repo.revparse_single(ref).peel(pygit2.Tree)
    except KeyError:
        return FrozenList()
    except pygit2.GitError:
        return None
    return FrozenList(path for path in paths(tree) if OID.fullmatch(path))


@final
@record
class Notes:
    ref: str
    message: str
    texts: Mapping[str, str]


type Blobs = Sequence[tuple[str, pygit2.Oid]]


def folders(tree: pygit2.Tree | None) -> FrozenOrderedDict[str, pygit2.Tree]:
    return FrozenOrderedDict(
        (str(entry.name), entry)
        for entry in tree or ()
        if isinstance(entry, pygit2.Tree)
    )


def names(tree: pygit2.Tree | None) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(str(entry.name) for entry in tree or ())


def folder_of(pair: tuple[str, pygit2.Oid]) -> str:
    name, _ = pair
    return name[:FAN]


def fans_out(
    pair: tuple[str, pygit2.Oid],
    *,
    held: Container[str],
    fanned: Container[str],
) -> bool:
    name, _ = pair
    return name not in held and folder_of(pair) in fanned


def builder(
    repo: Repository, *, tree: pygit2.Tree | None
) -> pygit2.TreeBuilder:
    return repo.TreeBuilder(tree) if tree is not None else repo.TreeBuilder()


def planted(
    repo: Repository, *, tree: pygit2.Tree | None, blobs: Blobs
) -> pygit2.Oid:
    held, fanned = names(tree), folders(tree)
    built = builder(repo, tree=tree)
    deeper = FrozenList(
        pair for pair in blobs if fans_out(pair, held=held, fanned=fanned)
    )
    for name, blob in blobs:
        if not fans_out((name, blob), held=held, fanned=fanned):
            built.insert(name, blob, FileMode.BLOB)
    for folder, inside in groupby(deeper, key=folder_of):
        rest = FrozenList((name[FAN:], blob) for name, blob in inside)
        planted_folder = planted(repo, tree=fanned.get(folder), blobs=rest)
        built.insert(folder, planted_folder, FileMode.TREE)
    return built.write()


def noted(
    repo: Repository,
    *,
    who: pygit2.Signature,
    old: pygit2.Reference | None,
    notes: Notes,
) -> pygit2.Oid:
    parent = old.peel(pygit2.Commit) if old is not None else None
    made = FrozenOrderedDict(
        (text, repo.create_blob(text.encode()))
        for text in FrozenOrderedSet(notes.texts.values())
    )
    blobs = FrozenList(
        sorted(
            (name, blob)
            for name, text in notes.texts.items()
            for blob in (made.get(text),)
            if blob is not None
        )
    )
    tree = planted(
        repo, tree=parent.tree if parent is not None else None, blobs=blobs
    )
    return repo.create_commit(
        None,
        who,
        who,
        notes.message,
        tree,
        [parent.id] if parent is not None else [],
    )


def swap(repo: Repository, *, who: pygit2.Signature, notes: Notes) -> None:
    with repo.transaction() as locked:
        locked.lock_ref(notes.ref)
        old = repo.references.get(notes.ref)
        new = noted(repo, who=who, old=old, notes=notes)
        locked.set_target(notes.ref, new)


def written(repo: Repository, *, notes: Notes) -> bool:
    try:
        swap(repo, who=pygit2.Signature(NAME, EMAIL), notes=notes)
    except pygit2.GitError, OSError:
        return False
    return True


def common_folder(repo: Repository) -> Path:
    folder = Path(repo.path)
    linked = folder / "commondir"
    if not linked.is_file():
        return folder
    return (folder / linked.read_text(encoding="utf-8").strip()).resolve()


def opened_file(handle: Path) -> str | None:
    try:
        return str(handle.readlink())
    except OSError:
        return None


def open_anywhere(path: Path) -> bool:
    return not PROCESSES_OPEN.is_dir() or any(
        opened_file(handle) == str(path)
        for handle in PROCESSES.glob("[0-9]*/fd/*")
    )


def abandoned(lock: Path, *, now: float) -> bool:
    try:
        age = now - lock.stat().st_mtime
    except OSError:
        return False
    return age > LOCK_SETTLED and not open_anywhere(lock)


def recover(repo: Repository, *, ref: str) -> None:
    lock = common_folder(repo) / f"{ref}.lock"
    if abandoned(lock, now=time()):
        lock.unlink(missing_ok=True)


def annotate(
    repo: Repository, *, notes: Notes, patience: float = SWAP_PATIENCE
) -> bool:
    return retried(
        repo, notes=notes, until=monotonic() + patience, pause=FIRST_PAUSE
    )


def retried(
    repo: Repository, *, notes: Notes, until: float, pause: float
) -> bool:
    return written(repo, notes=notes) or (
        monotonic() < until
        and waited(repo, notes=notes, until=until, pause=pause)
    )


def waited(
    repo: Repository, *, notes: Notes, until: float, pause: float
) -> bool:
    recover(repo, ref=notes.ref)
    sleep(pause)
    return retried(
        repo, notes=notes, until=until, pause=min(pause * 2, LONGEST_PAUSE)
    )


def entry(item: pygit2.IndexEntry, *, stage: int = 0) -> Entry:
    return Entry(
        path=str(item.path),
        mode=f"{item.mode:06o}",
        blob=str(item.id),
        stage=stage,
    )


def unmerged(index: pygit2.Index) -> FrozenList[Entry]:
    return conflicted(index.conflicts)


def conflicted(conflicts: Iterable[Sides] | None) -> FrozenList[Entry]:
    return FrozenList(
        entry(side, stage=stage)
        for conflict in conflicts or ()
        for stage, side in enumerate(conflict, start=1)
        if side is not None
    )


def entries(index: pygit2.Index) -> FrozenList[Entry]:
    return staged(index, sides=unmerged(index))


def staged(
    index: Iterable[pygit2.IndexEntry], *, sides: Sequence[Entry]
) -> FrozenList[Entry]:
    split = FrozenOrderedSet(side.path for side in sides)
    merged = FrozenList(entry(item) for item in index if item.path not in split)
    return FrozenList(
        sorted(
            (*merged, *sides),
            key=lambda listed: (path_bytes(listed.path), listed.stage),
        )
    )


def untracked_repositories(repo: Repository) -> FrozenList[str]:
    return FrozenList(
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
    folder: Path, *, path: str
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
    repo: Repository, *, whole: str, worktree: Sequence[Entry], prefix: str
) -> str:
    if not prefix:
        return whole
    if not any(listed.path.startswith(prefix) for listed in worktree):
        return EMPTY_TREE
    folder = prefix.removesuffix("/")
    return str(repo.revparse_single(f"{whole}:{folder}").id)


def ignored(repo: Repository, *, tracked: Iterable[Entry]) -> FrozenList[str]:
    return FrozenList(
        path
        for path in FrozenOrderedSet(listed.path for listed in tracked)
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
            ignored=ignored(repo, tracked=before),
        )
    )


def worktree(directory: str) -> Result[Snapshot, GitFailure]:
    try:
        return snapshot(directory)
    except (KeyError, pygit2.GitError) as failure:
        return Err(GitFailure(message=str(failure)))


def headed(blobs: Iterable[tuple[str, bytes]]) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (path, first.decode(errors="replace"))
        for path, data in blobs
        if data.startswith(SHEBANG)
        for first in data.splitlines()[:1]
    )


def shebangs(
    root: str, *, among: Iterable[Entry]
) -> Result[FrozenOrderedDict[str, str], GitFailure]:
    repo = repository(root)
    if isinstance(repo, Err):
        return Err(repo.error)
    return Ok(
        headed(
            (listed.path, blob.data)
            for listed in among
            for blob in (repo.value.get(listed.blob),)
            if isinstance(blob, pygit2.Blob)
        )
    )


def scripts(
    root: str, *, among: Iterable[Entry]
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
