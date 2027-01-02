from functools import partial
from json import dumps
from pathlib import Path, PurePosixPath
from stat import S_ISDIR, S_ISREG
from typing import NamedTuple, Never, assert_never

import std.files
import std.result
from librarian.core.digests import content_digest
from librarian.shell.interfaces.digests import file_content_digest
from pygit2 import Blob, GitError
from std import blocking
from std.codec import Toml
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Effect, Steps, do, settled
from std.record import record, stateful
from std.result import Err, Ok, Result, catching
from std.schema import Malformed
from std.stream import streamed
lazy from std.collections import OrderedSequence

from checks.base.git_index import project, tracked
from checks.plan.command_checks import CHECKS_TOML, CaseManifest, load, nameable
from checks.plan.declaration import Context
from checks.plan.selection import Project
from checks.runtime.git import Repository, repository, untracked, worktree
from checks.runtime.schemas import decode_checks
lazy from checks.base.git_index import GitFailure, Snapshot
lazy from checks.plan.command_checks import ChecksFile, Manifests
lazy from checks.plan.declaration import Check
lazy from checks.plan.package import Run


@stateful
class Declared:
    toolchain: str
    checks: FrozenList[Check]


def read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_bytes().decode().replace("\r\n", "\n")


@std.result.do
def tracked_snapshot(project: Path) -> std.result.Steps[Snapshot, GitFailure]:
    snapshot = yield from worktree(project)
    return tracked(snapshot)


def context_of(run: Run) -> Context:
    return Context(
        project=run.project,
        standards=run.home,
        pins=run.pins,
        snapshot=tracked_snapshot(run.project),
        logs=run.logs,
        tools=run.tools,
        environment=run.environment,
        languages=run.languages,
    )


@do
def declared(run: Run, *, context: Context) -> Steps[Declared, Never]:
    found = yield from run.package.checks(context)
    return Declared(toolchain=run.package.toolchain(context), checks=found)


class Input(NamedTuple):
    kind: str
    name: str
    value: str


@record
class InputMissing:
    message: str


def input_digest(entries: OrderedSequence[Input]) -> str:
    return content_digest(dumps(entries, separators=(",", ":")).encode())


@do
def tree_entry(path: Path) -> Steps[Input | None, OSError]:
    found = yield from (path >> std.files.link_stat)
    if S_ISREG(found.st_mode):
        digest = yield from file_content_digest(path)
        return Input(kind="file", name=path.name, value=digest)
    if S_ISDIR(found.st_mode):
        digest = yield from tree_hash(path)
        return (
            Input(kind="tree", name=path.name, value=digest) if digest else None
        )
    return None


@blocking.step(catching=OSError)
def listing(directory: Path) -> FrozenList[Path]:
    return FrozenList.of(sorted(directory.iterdir()))


@do
def tree_hash(directory: Path) -> Steps[str | None, OSError]:
    paths = yield from (directory >> listing)
    entries = yield from (streamed(paths) >> tree_entry ^ FrozenList)
    if None in entries:
        return None
    return input_digest(
        FrozenList.of(entry for entry in entries if entry is not None)
    )


def digest_at(path: Path, *, kind: str) -> Effect[str | None, OSError]:
    if kind == "file" and path.is_file():
        return file_content_digest(path)
    if kind == "tree" and path.is_dir():
        return tree_hash(path)
    return settled(Ok(None))


@do
def input_of(
    declaration: tuple[str, str],
    *,
    run: Run,
) -> Steps[Input, InputMissing]:
    kind, name = declaration
    match run.environment.get(name):
        case str() as value:
            pass
        case _:
            text = f"test requires environment variable `{name}`"
            missing = yield from Err(
                InputMissing(message=f"{text}; fix: export it")
            )
            return missing
    if kind == "env":
        return Input(kind=kind, name=name, value=value)
    digest = (
        (yield from (digest_at(run.project / value, kind=kind) | Ok(None)))
        if value
        else None
    )
    if digest:
        return Input(kind=kind, name=name, value=digest)
    expected = "file" if kind == "file" else "folder of plain files and folders"
    text = f"test requires a readable {expected} named by `{name}`"
    unreadable = yield from Err(
        InputMissing(message=f"{text}; fix: point it to the fixture")
    )
    return unreadable


@do
def test_inputs_of(run: Run) -> Steps[str | None, InputMissing]:
    declarations = (
        ("env", run.test_env),
        ("file", run.test_file_variables),
        ("tree", run.test_trees),
    )
    wanted = FrozenList.of(
        (kind, name)
        for kind, names in declarations
        for name in FrozenOrderedSet.of(sorted(names))
    )
    given = yield from (
        streamed(wanted) >> partial(input_of, run=run) ^ FrozenList
    )
    return digest_if_present(given)


def digest_if_present(entries: OrderedSequence[Input]) -> str | None:
    return input_digest(entries) if entries else None


@catching(GitError, KeyError, ValueError, UnicodeError)
def case_text(repo: Repository, *, blob: str) -> str:
    match repo.get(blob):
        case Blob() as found:
            return found.data.decode()
        case _:
            message = "missing case manifest blob"
            raise ValueError(message)


def case_manifest(
    repo: Repository,
    *,
    blob: str,
) -> Result[CaseManifest, Malformed]:
    match source := case_text(repo, blob=blob):
        case Err(error):
            return Err(Malformed(message=str(error)))
        case Ok(text):
            return Toml(CaseManifest).parse(text)
        case _:
            assert_never(source)


def case_manifests(
    document: Result[ChecksFile, Malformed] | None,
    *,
    context: Context,
) -> Manifests:
    match document, context.snapshot:
        case Ok(data), Ok(snapshot):
            pass
        case _:
            return FrozenOrderedDict()
    wanted = FrozenOrderedSet.of(
        fields.cases
        for fields in data.checks
        if fields is not None and isinstance(fields.cases, PurePosixPath)
    )
    if not wanted:
        return FrozenOrderedDict()
    match found := repository(snapshot.root):
        case Err(error):
            return FrozenOrderedDict.of_pairs(
                (name, Err(Malformed(message=error.message))) for name in wanted
            )
        case Ok(repo):
            return FrozenOrderedDict.of_pairs(
                (entry.path, case_manifest(repo, blob=entry.blob))
                for entry in project(tracked(snapshot))
                if entry.path in wanted and entry.mode in {"100644", "100755"}
            )
        case _:
            assert_never(found)


def project_of(run: Run, *, context: Context) -> Project:
    language = run.package.language
    members = FrozenList.of(run.package.packages(context))
    root = run.project
    declared_checks = (
        None if untracked(root, name=CHECKS_TOML) else read(root / CHECKS_TOML)
    )
    document = (
        decode_checks(declared_checks) if declared_checks is not None else None
    )
    return Project(
        language=language,
        members=members,
        command_checks=load(
            document,
            manifests=case_manifests(document, context=context),
            language=language,
            packages=nameable(
                members,
                scope=run.package.command_check_scope,
            ),
        ),
        context=context,
    )
