from hashlib import file_digest, sha256
from json import dumps
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import final
lazy from collections.abc import Sequence

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result

from checks.plan.command_checks import CHECKS_TOML, load, nameable
from checks.plan.declaration import Context
from checks.plan.selection import Project
from checks.runtime.git import untracked, worktree
from checks.runtime.schemas import decode_checks
lazy from checks.plan.declaration import Check
lazy from checks.runtime.package import Run


@final
@record
class Declared:
    toolchain: str
    checks: FrozenList[Check]


def read(folder: str, *, name: str) -> str | None:
    path = Path(folder, name)
    if not path.is_file():
        return None
    return path.read_bytes().decode().replace("\r\n", "\n")


def context_of(run: Run) -> Context:
    return Context(
        project=run.project,
        standards=run.home,
        pins=run.pins,
        snapshot=worktree(run.project),
        logs=run.logs,
        tools=run.tools,
        environment=run.environment,
        languages=run.languages,
    )


def declared(run: Run, *, context: Context) -> Declared:
    return Declared(
        toolchain=run.package.toolchain(context),
        checks=run.package.checks(context),
    )


type Input = tuple[str, str, str]


def input_digest(entries: Sequence[Input]) -> str:
    return sha256(dumps(entries, separators=(",", ":")).encode()).hexdigest()


def file_hash(path: Path) -> str:
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def tree_entry(path: Path) -> Input | None:
    mode = path.stat(follow_symlinks=False).st_mode
    if S_ISREG(mode):
        return "file", path.name, file_hash(path)
    if S_ISDIR(mode) and (digest := tree_hash(path)) is not None:
        return "tree", path.name, digest
    return None


def tree_hash(directory: Path) -> str | None:
    entries = FrozenList(
        tree_entry(path) for path in sorted(directory.iterdir())
    )
    if None in entries:
        return None
    return input_digest(
        FrozenList(entry for entry in entries if entry is not None)
    )


def fixture_digest(run: Run, *, value: str, kind: str) -> str | None:
    if not value:
        return None
    path = Path(run.project, value)
    try:
        if kind == "file" and path.is_file():
            return file_hash(path)
        if kind == "tree" and path.is_dir():
            return tree_hash(path)
    except OSError:
        return None
    return None


def input_of(run: Run, *, name: str, kind: str) -> Result[Input, str]:
    value = run.environment.get(name)
    if value is None:
        return Err(
            f"test requires environment variable `{name}`; fix: export it"
        )
    if kind == "env":
        return Ok((kind, name, value))
    if (digest := fixture_digest(run, value=value, kind=kind)) is not None:
        return Ok((kind, name, digest))
    expected = "file" if kind == "file" else "folder of plain files and folders"
    return Err(
        f"test requires a readable {expected} named by `{name}`; fix: point it to the fixture"
    )


def test_inputs_of(run: Run) -> Result[str | None, str]:
    declarations = (
        ("env", run.test_env),
        ("file", run.test_files),
        ("tree", run.test_trees),
    )
    inputs = (
        input_of(run, name=name, kind=kind)
        for kind, names in declarations
        for name in FrozenOrderedSet(sorted(names))
    )
    entries = FrozenList[Input]()
    for entry in inputs:
        if isinstance(entry, Err):
            return Err(entry.error)
        entries += (entry.value,)
    return Ok(input_digest(entries) if entries else None)


def project_of(run: Run, *, context: Context) -> Project:
    language = run.package.language
    members = run.package.packages(context)
    declared_checks = (
        None
        if untracked(run.project, name=CHECKS_TOML)
        else read(run.project, name=CHECKS_TOML)
    )
    return Project(
        language=language,
        members=members,
        command_checks=load(
            decode_checks(declared_checks)
            if declared_checks is not None
            else None,
            language=language,
            packages=nameable(
                members,
                named=run.package.command_check_packages,
            ),
        ),
        context=context,
    )
