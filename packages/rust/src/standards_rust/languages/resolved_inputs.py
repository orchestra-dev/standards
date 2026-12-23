from functools import partial
from os import listdir
from os.path import relpath
from pathlib import Path
from stat import S_ISLNK
from typing import Final, Never
lazy from collections.abc import Iterable, Iterator

import std.effect
import std.result
from checks.base.git_index import project
from checks.languages.judging import utf8
from checks.plan.units import PartScope, ProjectedPart
from checks.runtime.adapters import scratch_directory
from checks.runtime.keying import Input, input_digest
from checks.runtime.process import invoked
from librarian.core.digests import content_digest
from librarian.core.keys import Key
from std import blocking, result
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.effect import Effect, Scope, settled
from std.files import FileKind, file_kind, file_stat, read
from std.result import Err, Ok
from std.schema import Malformed
from std.stream import each
lazy from checks.base.git_index import Snapshot
lazy from checks.plan.declaration import Context

from standards_rust.languages.resolved import (
    NIGHTLY,
    canonical,
    cargo_command,
    cargo_lock,
    cargo_metadata,
    lock_options,
    metadata_command,
    optional_file,
    rustup,
)
from standards_rust.languages.units import RUSTFMT_CONFIGS
lazy from standards_rust.languages.resolved import WorkspaceFields

ENVIRONMENT: Final = FrozenOrderedSet((
    "RUSTFMT",
    "RUSTFMT_CONFIG_PATH",
    "RUSTFMT_LOG",
    "RUSTFLAGS",
    "CARGO_ENCODED_RUSTFLAGS",
    "RUSTC",
    "RUSTUP_TOOLCHAIN",
    "CARGO_BUILD_TARGET",
    "CARGO_BUILD_RUSTC",
    "CARGO_BUILD_RUSTFLAGS",
    "CARGO_BUILD_RUSTDOCFLAGS",
    "RUSTC_BOOTSTRAP",
))
FOLDERS: Final = FrozenOrderedSet((".git", "target"))


def environment(context: Context) -> Iterator[Input]:
    return (
        Input(kind="environment", name=name, value=value)
        for name, value in sorted(context.environment.items())
        if name in ENVIRONMENT
        or name.startswith(("CARGO_TARGET_", "CARGO_PROFILE_"))
    )


@std.effect.do
def config_folder(folder: Path) -> std.effect.Steps[Path | None, OSError]:
    for name in ("config", "config.toml"):
        path = folder / name
        if (yield from optional_file(path)):
            return path
    return None


def cargo_configuration(context: Context) -> Iterator[Path]:
    root = context.project
    for folder in (root, *root.parents):
        yield folder / ".cargo"
    if cargo_home := context.environment.get("CARGO_HOME"):
        yield Path(cargo_home)
    elif user_home := context.environment.get("HOME"):
        yield Path(user_home) / ".cargo"


def metadata(
    context: Context,
    *,
    cargo: OrderedSequence[str],
    options: Iterable[str],
) -> Effect[WorkspaceFields, Malformed]:
    command = metadata_command(cargo, options=options)
    return invoked(context, argv=command) >> cargo_metadata


@std.effect.do
def external_dependencies(
    context: Context,
    *,
    scratch: Path,
    cargo: OrderedSequence[str],
) -> std.effect.Steps[FrozenOrderedSet[Path], OSError | Malformed]:
    initial = yield from metadata(context, cargo=cargo, options=("--no-deps",))
    locked = yield from cargo_lock(initial, scratch=scratch)
    complete = yield from metadata(
        context,
        cargo=cargo,
        options=(
            *lock_options(locked, scratch=scratch),
            "--offline",
            "--all-features",
        ),
    )
    if initial.get("workspace_root") != complete.get(
        "workspace_root"
    ) or FrozenOrderedSet(initial.get("workspace_members")) != FrozenOrderedSet(
        complete.get("workspace_members")
    ):
        yield from Err(
            Malformed(message="Cargo workspace changed during input discovery")
        )
    return FrozenOrderedSet((
        locked,
        *(
            entry.get("manifest_path").parent
            for entry in complete.get("packages")
            if entry.get("source") is None
        ),
        *(
            path
            for entry in initial.get("packages")
            for spec in entry.get("dependencies")
            if (path := spec.get("path")) is not None
        ),
    ))


@std.effect.do
def directory_entries(
    folder: Path,
) -> std.effect.Steps[OrderedSequence[Path], OSError]:
    entries = partial(listdir, folder)
    names = yield from blocking.call(std.result.catching(OSError)(entries))
    return FrozenList(
        folder / name for name in sorted(names) if name not in FOLDERS
    )


@std.effect.do
def package_files(folder: Path) -> std.effect.Steps[FrozenList[Path], OSError]:
    groups = yield from (
        directory_entries(folder) >> each(package_entry, at_once=1)
    )
    return FrozenList(path for group in groups for path in group)


@std.effect.do
def package_directory(path: Path) -> std.effect.Steps[bool, OSError]:
    kind = yield from (path >> file_kind)
    if kind is FileKind.OTHER:
        error = OSError(str(path))
        yield from Err(error)
    return kind is FileKind.DIRECTORY


@std.effect.do
def package_entry(item: Path) -> std.effect.Steps[FrozenList[Path], OSError]:
    metadata = yield from (item >> file_stat(follow_symlinks=False))
    if S_ISLNK(metadata.st_mode):
        error = OSError(str(item))
        yield from Err(error)
    if (yield from package_directory(item)):
        files = yield from package_files(item)
        return files
    return FrozenList((item,))


@std.effect.do
def external_files(
    path: Path,
    *,
    root: Path,
) -> std.effect.Steps[FrozenList[Path], OSError]:
    if not (yield from package_directory(path)):
        return FrozenList((path,))
    absolute = yield from canonical(path)
    if absolute.is_relative_to(root):
        return FrozenList()
    files = yield from package_files(path)
    return files


@std.effect.do
def compiler_input(
    command: OrderedSequence[str],
    *,
    context: Context,
) -> std.effect.Steps[Input, Malformed | UnicodeDecodeError]:
    found = yield from invoked(context, argv=command)
    if found.status or not found.stdout.strip():
        yield from Err(Malformed(message=f"failed compiler probe {command}"))
    text = yield from utf8(found.stdout)
    return Input(kind="compiler", name=" ".join(command), value=text)


def compiler_inputs(
    context: Context,
    *,
    cargo: OrderedSequence[str],
) -> Effect[FrozenList[Input], Malformed | UnicodeDecodeError]:
    commands = (
        rustup("rustc", "-vV"),
        rustup("rustfmt", "--version"),
        FrozenList((*cargo, "fmt", "--version")),
        rustup("cargo", "--version"),
        FrozenList((
            "rustup",
            "component",
            "list",
            "--toolchain",
            NIGHTLY,
            "--installed",
        )),
        *(
            (FrozenList(("rustc", "-vV")), FrozenList(("cargo", "--version")))
            if cargo != rustup("cargo")
            else ()
        ),
    )
    probe = partial(compiler_input, context=context)
    return std.effect.collected(map(probe, commands), at_once=1)


def path_name(path: Path, *, root: Path, scratch: Path) -> str:
    if path == scratch / "Cargo.lock":
        return "generated/Cargo.lock"
    return Path(relpath(path, root)).as_posix()


@std.effect.do
def config_input(
    path: Path,
    *,
    root: Path,
    scratch: Path,
) -> std.effect.Steps[Input, OSError]:
    digest = yield from (path >> read(bytes) >> content_digest)
    return Input(
        kind="config",
        name=path_name(path, root=root, scratch=scratch),
        value=digest,
    )


@result.catching(UnicodeError, ValueError)
def key_in(
    context: Context,
    *,
    taken: Snapshot,
    configs: OrderedSequence[Input],
    compiler: OrderedSequence[Input],
) -> Key:
    sources = (
        Input(
            kind="source",
            name=entry.path.as_posix(),
            value=f"{entry.mode} {entry.blob}",
        )
        for entry in taken.worktree
    )
    inputs = FrozenList((*sources, *environment(context), *compiler, *configs))
    return Key(input_digest(inputs))


@std.effect.do
def present_config(path: Path) -> std.effect.Steps[Path | None, OSError]:
    if (yield from optional_file(path)):
        return path
    return None


@std.effect.do
def formatter_configs(
    context: Context,
    *,
    taken: Snapshot,
) -> std.effect.Steps[FrozenList[Path], OSError]:
    folders = FrozenOrderedSet((
        context.project,
        *(
            context.project / folder
            for entry in project(taken)
            if entry.path.suffix == ".rs"
            for folder in entry.path.parents
        ),
    ))
    choices = FrozenList(
        folder / name for folder in folders for name in RUSTFMT_CONFIGS
    )
    present = yield from (Ok(choices) >> each(present_config, at_once=1))
    return FrozenList(path for path in present if path is not None)


@std.effect.do
def prepared(
    scratch: Path,
    *,
    context: Context,
    taken: Snapshot,
) -> std.effect.Steps[Key, Malformed | OSError | UnicodeError | ValueError]:
    cargo = yield from cargo_command(context)
    dependencies = yield from external_dependencies(
        context, scratch=scratch, cargo=cargo
    )
    external = yield from std.effect.collected(
        (external_files(path, root=taken.root) for path in dependencies),
        at_once=1,
    )
    configs = yield from (
        Ok(cargo_configuration(context)) >> each(config_folder, at_once=1)
    )
    formatters = yield from formatter_configs(context, taken=taken)
    files = FrozenOrderedSet((
        *formatters,
        *(path for group in external for path in group),
        *(path for path in configs if path is not None),
    ))
    compiler = yield from compiler_inputs(context, cargo=cargo)
    describe = partial(config_input, root=taken.root, scratch=scratch)
    inputs = yield from std.effect.collected(map(describe, files), at_once=1)
    key = yield from key_in(
        context, taken=taken, configs=inputs, compiler=compiler
    )
    return key


def digest(context: Context) -> Effect[Key | None, Never, Scope]:
    match context.snapshot:
        case Ok(taken):
            inner = partial(prepared, context=context, taken=taken)
            return (
                scratch_directory(
                    context.environment, prefix="standards-cargo-key-"
                )
                >> inner
            ) | Ok(None)
        case _:
            return settled(Ok(None))


def workspace(context: Context) -> ProjectedPart:
    return ProjectedPart(scope=PartScope.WHOLE, digest=partial(digest, context))
