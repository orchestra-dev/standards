from json import dumps
from pathlib import Path, PurePosixPath
from typing import NamedTuple, assert_never, final

import std.effect
import std.result
from librarian.core.digests import content_digest
from librarian.shell.interfaces.digests import (
    directory_entries,
    file_content_digest,
)
from pygit2 import Blob, GitError
from std import runtime
from std.codec import Toml
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.files import FileKind
from std.record import stateful
from std.result import Err, Ok, Result, catching, collected, raised
from std.schema import Malformed
lazy from librarian.shell.interfaces.digests import DirectoryReads
lazy from std.collections import OrderedSequence

from checks.base.git_index import project, tracked
from checks.plan.command_checks import CHECKS_TOML, CaseManifest, load, nameable
from checks.plan.declaration import Context
from checks.plan.selection import Project
from checks.runtime.adapters import completed
from checks.runtime.git import Repository, repository, untracked, worktree
from checks.runtime.schemas import decode_checks
lazy from checks.base.git_index import GitFailure, Snapshot
lazy from checks.plan.command_checks import ChecksFile, Manifests
lazy from checks.plan.declaration import Check
lazy from checks.plan.package import Run


@final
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
        directories=run.directories,
    )


def declared(run: Run, *, context: Context) -> Declared:
    return Declared(
        toolchain=run.package.toolchain(context),
        checks=completed(run.package.checks(context)),
    )


class Input(NamedTuple):
    kind: str
    name: str
    value: str


def input_digest(entries: OrderedSequence[Input]) -> str:
    return content_digest(dumps(entries, separators=(",", ":")).encode())


@std.effect.do
def tree_entry(
    path: Path,
    *,
    kind: FileKind,
    reads: DirectoryReads | None,
) -> std.effect.Steps[Input | None, OSError]:
    match kind:
        case FileKind.REGULAR:
            content = yield from file_content_digest(path)
            return Input(kind="file", name=path.name, value=content)
        case FileKind.DIRECTORY:
            digest = yield from tree_hash(path, reads=reads)
            return (
                Input(kind="tree", name=path.name, value=digest)
                if digest is not None
                else None
            )
        case _:
            return None


@std.effect.do
def tree_hash(
    directory: Path,
    *,
    reads: DirectoryReads | None,
) -> std.effect.Steps[str | None, OSError]:
    members = yield from directory_entries(
        directory, omit=FrozenOrderedSet(), reads=reads
    )
    entries = yield from std.effect.collected(
        (
            tree_entry(directory / name, kind=kind, reads=reads)
            for name, kind in members.items()
        ),
        at_once=1,
    )
    if None in entries:
        return None
    return input_digest(
        FrozenList(entry for entry in entries if entry is not None)
    )


@catching(OSError)
def digest_at(
    path: Path,
    *,
    kind: str,
    reads: DirectoryReads | None,
) -> str | None:
    if kind == "file" and path.is_file():
        return raised(file_content_digest(path) > runtime.run(core_limit=1))
    if kind == "tree" and path.is_dir():
        tree = tree_hash(path.resolve(strict=True), reads=reads)
        return raised(tree > runtime.run(core_limit=1))
    return None


def fixture_digest(run: Run, *, value: str, kind: str) -> str | None:
    if not value:
        return None
    path = run.project / value
    match digest_at(path, kind=kind, reads=run.directories):
        case Ok(digest):
            return digest
        case _:
            return None


def input_of(run: Run, *, name: str, kind: str) -> Result[Input, str]:
    match run.environment.get(name):
        case str() as value:
            pass
        case _:
            return Err(
                f"test requires environment variable `{name}`; fix: export it"
            )
    if kind == "env":
        return Ok(Input(kind=kind, name=name, value=value))
    if digest := fixture_digest(run, value=value, kind=kind):
        return Ok(Input(kind=kind, name=name, value=digest))
    expected = "file" if kind == "file" else "folder of plain files and folders"
    return Err(
        f"test requires a readable {expected} named by `{name}`; fix: point it to the fixture"
    )


@std.result.do
def test_inputs_of(run: Run) -> std.result.Steps[str | None, str]:
    declarations = (
        ("env", run.test_env),
        ("file", run.test_file_variables),
        ("tree", run.test_trees),
    )
    inputs = collected(
        input_of(run, name=name, kind=kind)
        for kind, names in declarations
        for name in FrozenOrderedSet(sorted(names))
    )
    given = yield from inputs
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
    wanted = FrozenOrderedSet(
        fields.cases
        for fields in data.checks
        if fields is not None and isinstance(fields.cases, PurePosixPath)
    )
    if not wanted:
        return FrozenOrderedDict()
    match found := repository(snapshot.root):
        case Err(error):
            return FrozenOrderedDict(
                (name, Err(Malformed(message=error.message))) for name in wanted
            )
        case Ok(repo):
            return FrozenOrderedDict(
                (entry.path, case_manifest(repo, blob=entry.blob))
                for entry in project(tracked(snapshot))
                if entry.path in wanted and entry.mode in {"100644", "100755"}
            )
        case _:
            assert_never(found)


def project_of(run: Run, *, context: Context) -> Project:
    language = run.package.language
    members = FrozenList(run.package.packages(context))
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
