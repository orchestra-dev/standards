from functools import partial
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

from standards_testkit.helpers import GIT
from std import blocking
from std.codec import Json, Tags
from std.collections import FrozenOrderedDict
from std.command import Argv, executed
from std.consumers import collect
from std.effect import Environment, Scope, Steps, do
from std.files import ensured_directory, read, temp_directory, write
from std.result import Err, raised
from std.runtime import run
from std.schema import Malformed
from std.stream import streamed

from tests.snapshot_data import (
    DATA,
    FOLDERS,
    SCENARIOS,
    Comparison,
    GitEvidence,
    dirty,
    unborn,
    unstaged,
)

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


FILES: Final = ("ls-files", "-s", "-z", "--", ".")


@do
def output(
    directory: Path,
    *arguments: str,
    index: Path | None = None,
) -> Steps[bytes, OSError, Environment]:
    environment = (
        GIT | FrozenOrderedDict.of({"GIT_INDEX_FILE": str(index)})
        if index is not None
        else GIT
    )
    done = yield from Argv.of("git", *arguments) >> executed(
        cwd=directory, env=environment
    )
    if done.status and (arguments != GREP or done.status != 1):
        yield from Err(OSError(f"git {arguments}: {done.stderr!r}"))
    return done.stdout


@do
def staged(
    directory: Path,
    *,
    index: Path,
) -> Steps[None, OSError, Environment]:
    location = yield from output(
        directory, "rev-parse", "--path-format=absolute", "--git-path", "index"
    )
    source = Path(location.decode().strip())
    yield from (source >> read(bytes) >> write(bytes) >> index)
    _ = yield from output(directory, "add", "-A", "--", ".", index=index)


@do
def tree(directory: Path, *, index: Path) -> Steps[str, OSError, Environment]:
    raw = yield from output(directory, "rev-parse", "--show-prefix")
    prefix = raw.decode().strip()
    options = (f"--prefix={prefix}",) if prefix else ()
    result = yield from output(directory, "write-tree", *options, index=index)
    return result.decode().strip()


@do
def compare(
    directory: Path,
    *,
    index: Path,
) -> Steps[Comparison, OSError, Environment]:
    location = yield from output(directory, "rev-parse", "--show-toplevel")
    top = Path(location.decode().strip())
    yield from staged(directory, index=index)
    project = yield from output(directory, *FILES, index=index)
    tree_id = yield from tree(directory, index=index)
    if directory != top:
        yield from staged(top, index=index)
    worktree = yield from output(top, *FILES, index=index)
    ignored = yield from output(
        directory, "ls-files", "-ci", "--exclude-standard", "-z"
    )
    actual = yield from output(top, *FILES)
    scripts = yield from output(top, *GREP)
    staged_scripts = yield from output(top, *GREP, index=index)
    return Comparison(
        project=project.decode("latin-1"),
        tree=tree_id,
        worktree=worktree.decode("latin-1"),
        ignored=ignored.decode(),
        index=actual.decode("latin-1"),
        scripts=scripts.decode(),
        staged_scripts=staged_scripts.decode(),
    )


def examples(scratch: Path) -> Iterator[tuple[str, Path]]:
    root = dirty(scratch / "dirty")
    for folder in FOLDERS:
        yield folder, root / folder
    for name, prepare in SCENARIOS.items():
        repo = dirty(scratch / name)
        yield name, prepare(repo)
    yield "intent", unstaged(scratch / "intent")


def prepared(scratch: Path) -> FrozenOrderedDict[str, Path]:
    unborn(dirty(scratch / "missing"))
    return FrozenOrderedDict(examples(scratch))


@do
def named_comparison(
    example: tuple[str, Path],
    *,
    index: Path,
) -> Steps[tuple[str, Comparison], OSError, Environment]:
    name, folder = example
    found = yield from compare(folder, index=index)
    return name, found


@do
def captured(scratch: Path) -> Steps[GitEvidence, OSError, Environment]:
    version = yield from output(scratch, "--version")
    paths = yield from blocking.call(partial(prepared, scratch))
    root = scratch / "intent"
    _ = yield from output(root, "add", "-N", "new.txt")
    index = yield from ((root / ".git/index") >> read(bytes))
    empty = yield from output(root, "hash-object", "-t", "tree", "/dev/null")
    refused = yield from Argv.of("git", "add", "-A", "--dry-run") >> executed(
        cwd=scratch / "missing", env=GIT
    )
    if not refused.status or b"unborn" not in refused.stderr:
        yield from Err(OSError(refused.stderr))
    compare_one = partial(named_comparison, index=scratch / "index")
    comparisons = yield from (
        streamed(paths.items()) >> compare_one ^ collect()
    )
    cases = FrozenOrderedDict(comparisons)
    return GitEvidence(
        version=version.decode().strip(),
        cases=cases,
        intent_index=index.hex(),
        empty_tree=empty.decode().strip(),
        unborn_status=refused.status,
    )


@do
def refresh() -> Steps[None, OSError | Malformed, Scope | Environment]:
    scratch = yield from temp_directory()
    evidence = yield from captured(scratch)
    text = yield from Json(GitEvidence, tags=Tags.OMITTED).render(evidence)
    yield from (DATA.parent >> ensured_directory)
    yield from (f"{text}\n" >> write(str, mode="replace") >> DATA)


def main() -> None:
    raised(refresh() > run)
