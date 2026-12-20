from collections.abc import Callable
from os import fsdecode, fsencode
from pathlib import Path
from typing import Annotated, Final, final

import pygit2
from pygit2.enums import FileMode
from standards_testkit.worktrees import track, tracked
from std.collections import FrozenOrderedDict
from std.record import record
from std.schema import Pattern

DATA: Final = Path(__file__).parent / "data/git-snapshots.json"
SCRIPT: Final = "#!/bin/sh\necho ran\n"
ODD: Final = b"latin-\xff.txt"


@final
@record
class Comparison:
    project: str
    tree: str
    worktree: str
    ignored: str
    index: str
    scripts: str
    staged_scripts: str


@final
@record
class GitEvidence:
    version: Annotated[str, Pattern(regex=r"^git version [0-9][^\n]*$")]
    cases: FrozenOrderedDict[str, Comparison]
    intent_index: str
    unborn_status: int
    empty_tree: str

    def comparison(self, scenario: str) -> Comparison:
        answer = self.cases.get(scenario)
        assert answer is not None, scenario
        return answer


def commit(root: Path) -> str:
    repo = pygit2.Repository(root)
    person = pygit2.Signature("fixture", "fixture@localhost", 1700000000, 0)
    tree = repo.index.write_tree()
    return str(
        repo.create_commit(
            "HEAD",
            person,
            person,
            "fixture",
            tree,
            [] if repo.head_is_unborn else [repo.head.target],
        )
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
    track_ignored(root)
    _ = commit(root)


def track_ignored(root: Path) -> None:
    tracked(root)
    track(root / "project/debug.log")
    track(root / "build/tracked.o")


def dirtied(root: Path) -> None:
    write(root / "modified.txt", "after\n")
    (root / "deleted.txt").unlink()
    (root / "project/gone.py").unlink()
    (root / "mode.sh").chmod(0o755)
    write(root / "staged.txt", "second\n")
    track(root / "staged.txt")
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


def dirty(path: Path) -> Path:
    _ = pygit2.init_repository(path, initial_head="main")
    committed(path)
    dirtied(path)
    return path


def linked(root: Path) -> Path:
    checkout = root.parent / "other"
    _ = pygit2.Repository(root).add_worktree("other", str(checkout))
    write(checkout / "project/only-here.py", "VALUE = 4\n")
    (checkout / "kept.txt").unlink()
    return checkout / "project"


def conflict(root: Path) -> Path:
    repo = pygit2.Repository(root)
    index = repo.index
    index.add_all()

    def entry(text: str) -> pygit2.IndexEntry:
        return pygit2.IndexEntry(
            "kept.txt", repo.create_blob(text), FileMode.BLOB
        )

    index.add_conflict(entry("kept\n"), entry("ours\n"), entry("theirs\n"))
    index.write()
    write(
        root / "kept.txt",
        "<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> theirs\n",
    )
    return root


def embed(folder: Path) -> str:
    _ = pygit2.init_repository(folder, initial_head="main")
    write(folder / "inner.txt", "inner\n")
    tracked(folder)
    return commit(folder)


def repositories(root: Path) -> Path:
    _ = embed(root / "vendor/inner")
    (root / "trees").mkdir()
    _ = pygit2.Repository(root).add_worktree("agent", str(root / "trees/agent"))
    return root


def invalid_git_entries(root: Path) -> Path:
    write(root / "moved/.git", "gitdir: /nonexistent/place\n")
    write(root / "moved/tool", SCRIPT, mode=0o755)
    write(root / "moved/deep/kept.txt", "kept\n")
    write(root / "moved/deep/scratch.log", "ignored\n")
    (root / "hollow/.git").mkdir(parents=True)
    write(root / "hollow/kept.txt", "kept\n")
    (root / "hollow/link").symlink_to("kept.txt")
    _ = embed(root / "hollow/inner")
    return root


def unborn(root: Path) -> None:
    _ = pygit2.init_repository(root / "unborn")
    write(root / "unborn/inner.txt", "inner\n")


def advanced_link(root: Path) -> Path:
    inner = root / "vendor/inner"
    repo = pygit2.Repository(root)
    index = repo.index
    index.add_all()
    first = embed(inner)
    initial = pygit2.Oid(hex=first)
    index.add(pygit2.IndexEntry("vendor/inner", initial, FileMode.COMMIT))
    index.write()
    _ = commit(root)
    write(inner / "inner.txt", "moved\n")
    tracked(inner)
    _ = commit(inner)
    return root


def ignored_modes(root: Path) -> Path:
    pygit2.Repository(root).config.set_multivar("core.filemode", "^", "false")
    return root


def raw_name(root: Path) -> Path:
    path = fsdecode(fsencode(root) + b"/" + ODD)
    _ = Path(path).write_bytes(b"bytes\n")
    return root


def unstaged(root: Path) -> Path:
    _ = pygit2.init_repository(root, initial_head="main")
    write(root / "new.txt", "new\n")
    return root


FOLDERS: Final = ("", "project", "project/src")
SCENARIOS: Final = FrozenOrderedDict[str, Callable[[Path], Path]]((
    ("linked", linked),
    ("conflict", conflict),
    ("repositories", repositories),
    ("invalid", invalid_git_entries),
    ("advanced", advanced_link),
    ("no_modes", ignored_modes),
    ("raw_name", raw_name),
))
