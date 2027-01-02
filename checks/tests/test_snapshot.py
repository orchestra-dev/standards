from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

import pygit2
import pytest
from standards_testkit.helpers import NO_REPOSITORY, decode_json, ok
from std.codec import Json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.record import amend, to
from std.result import Err, Ok
lazy from std.collections import OrderedSet

from checks.base.git_index import (
    Entry,
    GitFailure,
    Snapshot,
    path_bytes,
    project,
    project_entries,
    tracked,
)
from checks.runtime.git import (
    repository,
    scripts,
    snapshot,
    tracks_modes,
    untracked,
)
from tests.snapshot_data import (
    DATA,
    FOLDERS,
    ODD,
    Comparison,
    GitEvidence,
    advanced_link,
    conflict,
    dirty,
    ignored_modes,
    invalid_git_entries,
    linked,
    raw_name,
    repositories,
    unborn,
    unstaged,
)

EMPTY_BLOB: Final = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def shebangs(found: str) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet.of(
        PurePosixPath(path)
        for path, _, line in (
            record.rpartition("\0") for record in found.split("\0#!/\n")
        )
        if line == "1"
    )


@pytest.fixture(scope="module")
def oracle() -> GitEvidence:
    return decode_json(DATA.read_text(encoding="utf-8"), schema=GitEvidence)


def test_snapshot_recordings_require_a_git_version(oracle: GitEvidence) -> None:
    empty = amend(oracle, to(GitEvidence, version=" "))
    codec = Json(GitEvidence)
    text = ok(codec.render(empty))
    assert isinstance(codec.parse(text), Err)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return dirty(tmp_path / "repository")


def taken_in(directory: Path) -> Snapshot:
    return ok(snapshot(directory))


def names(text: bytes) -> Iterator[str]:
    return (path for path in text.decode().split("\0") if path)


def paths(entries: Iterable[Entry]) -> Iterator[str]:
    return (entry.path.as_posix() for entry in entries)


def at(entries: Iterable[Entry], path: PurePosixPath) -> Entry:
    return next(entry for entry in entries if entry.path == path)


def records(entries: Iterable[Entry]) -> bytes:
    return b"".join(
        b"%s %s %d\t%s\0"
        % (
            entry.mode.encode(),
            entry.blob.encode(),
            entry.stage,
            path_bytes(entry.path),
        )
        for entry in entries
    )


def ignored_in_project(taken: Snapshot) -> Iterator[str]:
    return (
        path.removeprefix(taken.prefix)
        for path in taken.ignored
        if path.startswith(taken.prefix)
    )


def assert_agrees_with_git(
    expected: Comparison,
    directory: Path,
) -> Snapshot:
    taken = taken_in(directory)
    top = taken.root
    assert records(project(taken)) == expected.project.encode("latin-1")
    assert taken.tree == expected.tree
    assert records(taken.worktree) == expected.worktree.encode("latin-1")
    ignored = names(expected.ignored.encode())
    assert FrozenList.of(ignored_in_project(taken)) == FrozenList.of(ignored)
    assert records(taken.index) == expected.index.encode("latin-1")
    assert ok(scripts(top, among=taken.index)) == shebangs(expected.scripts)
    assert ok(scripts(top, among=taken.worktree)) == shebangs(
        expected.staged_scripts
    )
    return taken


@pytest.mark.parametrize("folder", FOLDERS)
def test_a_dirty_worktree_gives_the_listing_and_tree_git_gives(
    oracle: GitEvidence,
    root: Path,
    folder: str,
) -> None:
    taken = assert_agrees_with_git(oracle.comparison(folder), root / folder)
    assert tracks_modes(root)
    assert taken.prefix == (f"{folder}/" if folder else "")
    assert taken.root == root.resolve()


def test_the_snapshot_holds_what_the_fixture_did(root: Path) -> None:
    taken = taken_in(root / "project")
    tracked = FrozenOrderedSet.of(paths(taken.index))
    present = FrozenOrderedSet.of(paths(taken.worktree))
    assert "deleted.txt" in tracked
    assert "deleted.txt" not in present
    assert at(taken.index, PurePosixPath("mode.sh")).mode == "100644"
    assert at(taken.worktree, PurePosixPath("mode.sh")).mode == "100755"
    assert at(taken.worktree, PurePosixPath("link")).mode == "120000"
    assert "new.txt" not in tracked
    assert "new.txt" in present
    for absent in ("scratch.log", "build/out.o", "empty"):
        assert absent not in present
    assert taken.ignored == ("build/tracked.o", "project/debug.log")
    entries = project(taken)
    assert FrozenList.of(paths(entries)) == (
        "debug.log",
        "naïve.txt",
        "new.py",
        "pyproject.toml",
        "src/app.py",
        "tool",
    )


def test_scripts_are_the_files_that_start_with_a_shebang(root: Path) -> None:
    taken = taken_in(root)
    assert ok(scripts(taken.root, among=taken.index)) == FrozenOrderedSet(
        PurePosixPath("mode.sh"),
        PurePosixPath("plain"),
        PurePosixPath("run.sh"),
    )
    assert ok(scripts(taken.root, among=taken.worktree)) == FrozenOrderedSet(
        PurePosixPath("fresh/deep/script"),
        PurePosixPath("mode.sh"),
        PurePosixPath("plain"),
        PurePosixPath("project/tool"),
        PurePosixPath("run.sh"),
    )
    plain = FrozenList.of(
        entry for entry in taken.worktree if entry.mode == "100644"
    )
    assert ok(scripts(taken.root, among=plain)) == FrozenOrderedSet(
        PurePosixPath("plain"), PurePosixPath("project/tool")
    )


def test_the_real_index_and_the_worktree_are_left_alone(root: Path) -> None:
    index = root / ".git/index"
    before = index.read_bytes()
    repo = pygit2.Repository(root)
    status = FrozenOrderedDict.of(repo.status())
    taken = taken_in(root)
    _ = scripts(taken.root, among=taken.worktree)
    assert index.read_bytes() == before
    assert FrozenOrderedDict.of(repo.status()) == status


def test_outside_a_git_worktree_there_is_no_snapshot(tmp_path: Path) -> None:
    assert snapshot(tmp_path) == Err(
        GitFailure(message=f"no Git repository at {tmp_path}"),
    )
    _ = pygit2.init_repository(tmp_path / "bare.git", bare=True)
    bare = snapshot(tmp_path / "bare.git")
    assert isinstance(bare, Err)
    assert bare.error.message.endswith("bare.git/ has no worktree")


def test_a_linked_worktree_has_its_own_snapshot(
    oracle: GitEvidence,
    root: Path,
) -> None:
    checkout = linked(root)
    taken = assert_agrees_with_git(oracle.comparison("linked"), checkout)
    assert "project/only-here.py" in paths(taken.worktree)
    assert "project/only-here.py" not in paths(taken_in(root).worktree)


def test_a_tree_in_linked_git_metadata_is_outside_the_checkout(
    root: Path,
) -> None:
    checkout = linked(root)
    repo = pygit2.Repository(checkout)
    projection = Path(repo.path) / "librarian" / "tree"
    projection.mkdir(parents=True)
    assert ok(repository(projection)).path == repo.path
    assert not untracked(projection, name=PurePosixPath("exceptions.toml"))
    assert snapshot(projection) == Err(
        GitFailure(message=f"no Git worktree at {projection}"),
    )


def test_an_unmerged_path_keeps_its_three_sides_in_the_index(
    oracle: GitEvidence,
    root: Path,
) -> None:
    taken = assert_agrees_with_git(
        oracle.comparison("conflict"), conflict(root)
    )
    sides = FrozenList.of(
        entry.stage
        for entry in taken.index
        if entry.path == PurePosixPath("kept.txt")
    )
    assert sides == (1, 2, 3)
    assert all(entry.stage == 0 for entry in taken.worktree)


def test_an_intent_to_add_entry_is_listed_as_git_lists_it(
    oracle: GitEvidence,
    tmp_path: Path,
) -> None:
    folder = unstaged(tmp_path / "intent")
    _ = pygit2.Repository(folder).create_blob(b"")
    index = bytes.fromhex(oracle.intent_index)
    _ = (folder / ".git/index").write_bytes(index)
    taken = assert_agrees_with_git(oracle.comparison("intent"), folder)
    assert at(taken.index, PurePosixPath("new.txt")).blob == EMPTY_BLOB


def head_of(folder: Path) -> str:
    return str(pygit2.Repository(folder).head.target)


def test_an_untracked_repository_is_staged_as_a_link_to_its_commit(
    oracle: GitEvidence,
    root: Path,
) -> None:
    taken = assert_agrees_with_git(
        oracle.comparison("repositories"), repositories(root)
    )
    head = head_of(root / "vendor/inner")
    links = FrozenList.of(
        entry for entry in taken.worktree if entry.mode == "160000"
    )
    assert FrozenList.of(paths(links)) == ("trees/agent", "vendor/inner")
    assert at(links, PurePosixPath("vendor/inner")).blob == head


def test_a_folder_whose_git_entry_is_no_repository_is_staged_as_files(
    oracle: GitEvidence,
    root: Path,
) -> None:
    taken = assert_agrees_with_git(
        oracle.comparison("invalid"), invalid_git_entries(root)
    )
    head = head_of(root / "hollow/inner")
    present = FrozenOrderedSet.of(paths(taken.worktree))
    for path in (
        PurePosixPath("moved/tool"),
        PurePosixPath("moved/deep/kept.txt"),
        PurePosixPath("hollow/kept.txt"),
    ):
        assert at(taken.worktree, path).mode.startswith("100")
    assert at(taken.worktree, PurePosixPath("hollow/link")).mode == "120000"
    assert at(taken.worktree, PurePosixPath("hollow/inner")).blob == head
    for absent in ("moved", "hollow", "moved/.git", "moved/deep/scratch.log"):
        assert absent not in present


def test_an_untracked_repository_with_no_commit_fails_as_git_add_does(
    root: Path,
    oracle: GitEvidence,
) -> None:
    unborn(root)
    assert oracle.unborn_status != 0
    with pytest.raises(KeyError):
        _ = snapshot(root)


def test_a_tracked_link_follows_the_commit_of_its_repository(
    oracle: GitEvidence,
    root: Path,
) -> None:
    inner = root / "vendor/inner"
    taken = assert_agrees_with_git(
        oracle.comparison("advanced"), advanced_link(root)
    )
    repo = pygit2.Repository(inner)
    first = str(repo.revparse_single("HEAD^").id)
    assert at(taken.index, PurePosixPath("vendor/inner")).blob == first
    assert at(taken.worktree, PurePosixPath("vendor/inner")).blob == head_of(
        inner
    )


def test_without_file_modes_a_changed_mode_is_not_staged(
    oracle: GitEvidence,
    root: Path,
) -> None:
    taken = assert_agrees_with_git(
        oracle.comparison("no_modes"), ignored_modes(root)
    )
    assert not tracks_modes(root)
    assert at(taken.worktree, PurePosixPath("mode.sh")).mode == "100644"


def test_a_path_that_is_not_utf8_keeps_its_bytes(
    oracle: GitEvidence,
    root: Path,
) -> None:
    taken = assert_agrees_with_git(
        oracle.comparison("raw_name"), raw_name(root)
    )
    assert ODD + b"\0" in records(taken.worktree)


def test_a_folder_with_no_files_has_the_empty_tree(
    root: Path,
    oracle: GitEvidence,
) -> None:
    taken = taken_in(root / "empty")
    assert taken.prefix == "empty/"
    assert FrozenList.of(project(taken)) == ()
    assert taken.tree == oracle.empty_tree


def test_project_entries_are_the_project_s_worktree_entries_or_none() -> None:
    inside = Entry(path=PurePosixPath("app/a.py"), mode="100644", blob="blob")
    outside = Entry(
        path=PurePosixPath("app-old/b.py"), mode="100644", blob="blob"
    )
    worktree = FrozenList(inside, outside)
    taken = Snapshot(
        root=Path("/work"),
        prefix="app/",
        tree="tree",
        index=FrozenList(),
        worktree=worktree,
        ignored=FrozenList(),
    )
    assert project_entries(Ok(taken)) == (
        Entry(path=PurePosixPath("a.py"), mode="100644", blob="blob"),
    )
    assert project_entries(NO_REPOSITORY) == ()


def test_tracked_keeps_the_worktree_entries_the_index_holds() -> None:
    kept = Entry(path=PurePosixPath("a.py"), mode="100644", blob="blob")
    loose = Entry(path=PurePosixPath("b.py"), mode="100644", blob="blob")
    taken = Snapshot(
        root=Path("/work"),
        prefix="",
        tree="tree",
        index=FrozenList(amend(kept, to(Entry, blob="staged"))),
        worktree=FrozenList(kept, loose),
        ignored=FrozenList(),
    )
    assert tracked(taken) == amend(
        taken, to(Snapshot, worktree=FrozenList(kept))
    )
