from dataclasses import replace
from os import fsdecode, fsencode
from pathlib import Path, PurePosixPath
from typing import Final, Literal, final
lazy from collections.abc import Iterable, Iterator

import pytest
from standards_testkit.helpers import GIT, NO_REPOSITORY, ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.record import record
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
from checks.plan.declaration import Invocation
from checks.runtime.git import scripts, snapshot, tracks_modes
from checks.runtime.process import run, started
lazy from checks.runtime.process import ProcessResult

SCRIPT: Final = "#!/bin/sh\necho ran\n"
GREP: Final = (
    "grep",
    "--cached",
    "--no-full-name",
    "--no-recurse-submodules",
    "--no-color",
    "-G",
    "-z",
    "-n",
    "-o",
    "-m1",
    "--text",
    "-e",
    "^#!/",
    "--",
    ".",
)
EMPTY_BLOB: Final = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def shebangs(found: str) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet(
        PurePosixPath(path)
        for path, _, line in (
            record.rpartition("\0") for record in found.split("\0#!/\n")
        )
        if line == "1"
    )


def attempt(directory: Path, *arguments: str) -> ProcessResult:
    return run("git", "-C", str(directory), *arguments, env=GIT)


def git(directory: Path, *arguments: str) -> str:
    done = attempt(directory, *arguments)
    done.check_returncode()
    return done.stdout


def commit(directory: Path, message: str = "fixture") -> None:
    _ = git(directory, "commit", "-q", "-m", message)


def output(
    directory: Path,
    *arguments: str,
    index: Path | None = None,
) -> bytes:
    environment = FrozenOrderedDict.of({
        **GIT,
        **(
            FrozenOrderedDict.of({"GIT_INDEX_FILE": str(index)})
            if index
            else FrozenOrderedDict()
        ),
    })
    argv = FrozenList(("git", "-C", str(directory), *arguments))
    done = started(Invocation(argv=argv, cwd=str(directory), env=environment))
    assert done.status <= 1, done.stderr
    return done.stdout


@final
@record
class Oracle:
    scratch: Path

    def staged(self, directory: Path, *arguments: str) -> bytes:
        index = self.scratch / "index"
        index.unlink(missing_ok=True)
        real = Path(
            output(
                directory,
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "index",
            )
            .decode()
            .strip(),
        )
        if real.is_file():
            _ = index.write_bytes(real.read_bytes())
        _ = output(directory, "add", "-A", "--", ".", index=index)
        return output(directory, *arguments, index=index)

    def listing(self, directory: Path) -> bytes:
        return self.staged(directory, "ls-files", "-s", "-z", "--", ".")

    def tree(self, directory: Path) -> str:
        prefix = (
            output(directory, "rev-parse", "--show-prefix").decode().strip()
        )
        return (
            self
            .staged(
                directory,
                "write-tree",
                *((f"--prefix={prefix}",) if prefix else ()),
            )
            .decode()
            .strip()
        )


def write(
    path: Path,
    content: str | bytes,
    *,
    mode: int = 0o644,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_bytes(
        content.encode() if isinstance(content, str) else content,
    )
    path.chmod(mode)


def committed(root: Path) -> None:
    write(root / ".gitattributes", "* text=auto eol=lf\n")
    write(root / ".gitignore", "*.log\nbuild/\n")
    write(root / "exceptions.toml", b"# none\r\n")
    write(root / "kept.txt", "kept\n")
    write(root / "modified.txt", "before\n")
    write(root / "deleted.txt", "gone\n")
    write(root / "staged.txt", "first\n")
    write(root / "mode.sh", SCRIPT)
    write(root / "plain", SCRIPT)
    write(root / "run.sh", SCRIPT, mode=0o755)
    write(root / "late.txt", "the shebang is not first\n#!/bin/sh\n")
    write(root / "project/pyproject.toml", "[project]\n")
    write(root / "project/src/app.py", "VALUE = 1\n")
    write(root / "project/gone.py", "VALUE = 2\n")
    write(root / "project/naïve.txt", "accent\n")
    write(root / "project/debug.log", "tracked and ignored\n")
    write(root / "build/tracked.o", "tracked under an ignored folder\n")
    _ = git(root, "add", "-A")
    _ = git(root, "add", "-f", "project/debug.log", "build/tracked.o")
    commit(root)


def dirtied(root: Path) -> None:
    write(root / "modified.txt", "after\n")
    (root / "deleted.txt").unlink()
    (root / "project/gone.py").unlink()
    (root / "mode.sh").chmod(0o755)
    write(root / "staged.txt", "second\n")
    _ = git(root, "add", "staged.txt")
    write(root / "staged.txt", "third\n")
    write(root / "new.txt", "new\n")
    write(root / "crlf.txt", b"one\r\ntwo\r\n")
    binary = bytes(range(256))
    write(root / "binary.bin", binary)
    write(root / "project/new.py", "VALUE = 3\n")
    write(root / "project/tool", SCRIPT)
    write(root / "fresh/deep/script", SCRIPT, mode=0o755)
    write(root / "scratch.log", "ignored\n")
    write(root / "build/out.o", "ignored\n")
    (root / "empty").mkdir()
    (root / "link").symlink_to("kept.txt")


@pytest.fixture
def oracle(tmp_path: Path) -> Oracle:
    return Oracle(scratch=tmp_path)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "repository"
    path.mkdir()
    _ = git(path, "init", "-q", "-b", "main")
    committed(path)
    dirtied(path)
    return path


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
    oracle: Oracle,
    directory: Path,
    *,
    mode_config: Literal["true", "false"] = "true",
) -> Snapshot:
    taken = taken_in(directory)
    top = taken.root
    whole = records(taken.worktree)
    assert records(project(taken)) == oracle.listing(directory)
    assert taken.tree == oracle.tree(directory)
    assert whole == oracle.listing(top)
    ignored = output(directory, "ls-files", "-ci", "--exclude-standard", "-z")
    assert FrozenList(ignored_in_project(taken)) == FrozenList(
        names(
            ignored,
        )
    )
    assert records(taken.index) == output(
        top,
        "ls-files",
        "-s",
        "-z",
        "--",
        ".",
    )
    assert (mode_config == "true") == tracks_modes(top)
    assert ok(scripts(top, among=taken.index)) == shebangs(
        output(top, *GREP).decode(),
    )
    assert ok(scripts(top, among=taken.worktree)) == shebangs(
        oracle.staged(top, *GREP).decode(),
    )
    return taken


@pytest.mark.parametrize("folder", FrozenList(("", "project", "project/src")))
def test_a_dirty_worktree_gives_the_listing_and_tree_git_gives(
    oracle: Oracle,
    root: Path,
    folder: str,
) -> None:
    taken = assert_agrees_with_git(oracle, root / folder)
    assert taken.prefix == (f"{folder}/" if folder else "")
    assert taken.root == root.resolve()


def test_the_snapshot_holds_what_the_fixture_did(root: Path) -> None:
    taken = taken_in(root / "project")
    tracked = FrozenOrderedSet(paths(taken.index))
    present = FrozenOrderedSet(paths(taken.worktree))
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
    assert FrozenList(paths(entries)) == (
        "debug.log",
        "naïve.txt",
        "new.py",
        "pyproject.toml",
        "src/app.py",
        "tool",
    )


def test_scripts_are_the_files_that_start_with_a_shebang(root: Path) -> None:
    taken = taken_in(root)
    assert ok(scripts(taken.root, among=taken.index)) == FrozenOrderedSet((
        PurePosixPath("mode.sh"),
        PurePosixPath("plain"),
        PurePosixPath("run.sh"),
    ))
    assert ok(scripts(taken.root, among=taken.worktree)) == FrozenOrderedSet((
        PurePosixPath("fresh/deep/script"),
        PurePosixPath("mode.sh"),
        PurePosixPath("plain"),
        PurePosixPath("project/tool"),
        PurePosixPath("run.sh"),
    ))
    plain = FrozenList(
        entry for entry in taken.worktree if entry.mode == "100644"
    )
    assert ok(scripts(taken.root, among=plain)) == FrozenOrderedSet((
        PurePosixPath("plain"),
        PurePosixPath("project/tool"),
    ))


def test_the_real_index_and_the_worktree_are_left_alone(root: Path) -> None:
    index = root / ".git/index"
    before = index.read_bytes()
    status = git(root, "status", "--porcelain=v1", "-z")
    taken = taken_in(root)
    _ = scripts(taken.root, among=taken.worktree)
    assert index.read_bytes() == before
    assert git(root, "status", "--porcelain=v1", "-z") == status


def test_outside_a_git_worktree_there_is_no_snapshot(tmp_path: Path) -> None:
    assert snapshot(tmp_path) == Err(
        GitFailure(message=f"no Git repository at {tmp_path}"),
    )
    _ = git(tmp_path, "init", "-q", "--bare", "bare.git")
    bare = snapshot(tmp_path / "bare.git")
    assert isinstance(bare, Err)
    assert bare.error.message.endswith("bare.git/ has no worktree")


def test_a_linked_worktree_has_its_own_snapshot(
    oracle: Oracle,
    root: Path,
) -> None:
    linked = root.parent / "linked"
    _ = git(root, "worktree", "add", "-q", "-b", "other", str(linked))
    write(linked / "project/only-here.py", "VALUE = 4\n")
    (linked / "kept.txt").unlink()
    taken = assert_agrees_with_git(oracle, linked / "project")
    assert "project/only-here.py" in paths(taken.worktree)
    assert "project/only-here.py" not in paths(taken_in(root).worktree)


def test_an_unmerged_path_keeps_its_three_sides_in_the_index(
    oracle: Oracle,
    root: Path,
) -> None:
    _ = git(root, "add", "-A")
    commit(root, "dirty")
    _ = git(root, "checkout", "-q", "-b", "theirs")
    write(root / "kept.txt", "theirs\n")
    _ = git(root, "commit", "-q", "-a", "-m", "theirs")
    _ = git(root, "checkout", "-q", "main")
    write(root / "kept.txt", "ours\n")
    _ = git(root, "commit", "-q", "-a", "-m", "ours")
    assert attempt(root, "merge", "-q", "theirs").returncode == 1
    taken = assert_agrees_with_git(oracle, root)
    sides = FrozenList(
        entry.stage
        for entry in taken.index
        if entry.path == PurePosixPath("kept.txt")
    )
    assert sides == (1, 2, 3)
    assert all(entry.stage == 0 for entry in taken.worktree)


def test_an_intent_to_add_entry_is_listed_as_git_lists_it(
    oracle: Oracle,
    root: Path,
) -> None:
    _ = git(root, "add", "-N", "new.txt")
    taken = assert_agrees_with_git(oracle, root)
    assert at(taken.index, PurePosixPath("new.txt")).blob == EMPTY_BLOB


def embed(folder: Path) -> str:
    folder.mkdir(parents=True)
    _ = git(folder, "init", "-q")
    write(folder / "inner.txt", "inner\n")
    _ = git(folder, "add", "-A")
    commit(folder)
    return git(folder, "rev-parse", "HEAD").strip()


def test_an_untracked_repository_is_staged_as_a_link_to_its_commit(
    oracle: Oracle,
    root: Path,
) -> None:
    head = embed(root / "vendor/inner")
    _ = git(root, "worktree", "add", "-q", "-b", "agent", "trees/agent")
    taken = assert_agrees_with_git(oracle, root)
    links = FrozenList(
        entry for entry in taken.worktree if entry.mode == "160000"
    )
    assert FrozenList(paths(links)) == ("trees/agent", "vendor/inner")
    assert at(links, PurePosixPath("vendor/inner")).blob == head


def test_a_folder_whose_git_entry_is_no_repository_is_staged_as_files(
    oracle: Oracle,
    root: Path,
) -> None:
    write(root / "moved/.git", "gitdir: /nonexistent/place\n")
    write(root / "moved/tool", SCRIPT, mode=0o755)
    write(root / "moved/deep/kept.txt", "kept\n")
    write(root / "moved/deep/scratch.log", "ignored\n")
    (root / "hollow/.git").mkdir(parents=True)
    write(root / "hollow/kept.txt", "kept\n")
    (root / "hollow/link").symlink_to("kept.txt")
    head = embed(root / "hollow/inner")
    taken = assert_agrees_with_git(oracle, root)
    present = FrozenOrderedSet(paths(taken.worktree))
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
) -> None:
    _ = git(root, "init", "-q", "unborn")
    write(root / "unborn/inner.txt", "inner\n")
    assert attempt(root, "add", "-A", "--dry-run").returncode != 0
    with pytest.raises(KeyError):
        _ = snapshot(root)


def test_a_tracked_link_follows_the_commit_of_its_repository(
    oracle: Oracle,
    root: Path,
) -> None:
    inner = root / "vendor/inner"
    first = embed(inner)
    _ = git(root, "add", "-A")
    commit(root, "linked")
    write(inner / "inner.txt", "moved\n")
    _ = git(inner, "commit", "-q", "-a", "-m", "moved")
    taken = assert_agrees_with_git(oracle, root)
    assert at(taken.index, PurePosixPath("vendor/inner")).blob == first
    assert (
        at(taken.worktree, PurePosixPath("vendor/inner")).blob
        == git(inner, "rev-parse", "HEAD").strip()
    )


def test_without_file_modes_a_changed_mode_is_not_staged(
    oracle: Oracle,
    root: Path,
) -> None:
    _ = git(root, "config", "core.fileMode", "false")
    taken = assert_agrees_with_git(oracle, root, mode_config="false")
    assert at(taken.worktree, PurePosixPath("mode.sh")).mode == "100644"


def test_a_path_that_is_not_utf8_keeps_its_bytes(
    oracle: Oracle,
    root: Path,
) -> None:
    name = b"latin-\xff.txt"
    odd = Path(fsdecode(fsencode(root) + b"/" + name))
    _ = odd.write_bytes(b"bytes\n")
    taken = assert_agrees_with_git(oracle, root)
    assert name + b"\0" in records(taken.worktree)


def test_a_folder_with_no_files_has_the_empty_tree(root: Path) -> None:
    taken = taken_in(root / "empty")
    empty = git(root, "hash-object", "-t", "tree", "/dev/null").strip()
    assert taken.prefix == "empty/"
    assert FrozenList(project(taken)) == ()
    assert taken.tree == empty


def test_project_entries_are_the_project_s_worktree_entries_or_none() -> None:
    inside = Entry(path=PurePosixPath("app/a.py"), mode="100644", blob="blob")
    outside = Entry(
        path=PurePosixPath("app-old/b.py"), mode="100644", blob="blob"
    )
    worktree = FrozenList((inside, outside))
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
        index=FrozenList((replace(kept, blob="staged"),)),
        worktree=FrozenList((kept, loose)),
        ignored=FrozenList(),
    )
    assert tracked(taken) == replace(taken, worktree=FrozenList((kept,)))
