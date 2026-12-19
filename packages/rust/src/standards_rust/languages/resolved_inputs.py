from asyncio import to_thread
from functools import partial
from os import listdir
from os.path import relpath
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.languages.judging import utf8
from checks.plan.units import PartScope, ProjectedPart
from checks.runtime.keying import Input, file_hash, input_digest
from checks.runtime.process import invoked
from librarian.core.keys import Key
from std import effect, result
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.effect import Effect, threaded
from std.files import FileKind, file_kind, temp_directory
from std.result import Err, FailureError, Ok, raised
from std.runtime import run
from std.schema import Malformed
lazy from checks.base.git_index import Snapshot
lazy from checks.plan.declaration import Context

from standards_rust.languages.resolved import (
    NIGHTLY,
    canonical,
    cargo_command,
    cargo_metadata,
    lock_options,
    metadata_command,
    rustup,
)
lazy from standards_rust.languages.resolved import WorkspaceFields

ENVIRONMENT: Final = FrozenOrderedSet((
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


def optional_file(path: Path) -> bool:
    match run(file_kind(path), core_limit=1):
        case Err(FileNotFoundError()):
            return False
        case Err(error):
            raise error
        case Ok(FileKind.REGULAR):
            return True
        case _:
            raise OSError(str(path))


def config_folder(folder: Path) -> Iterator[Path]:
    for name in ("config", "config.toml"):
        path = folder / name
        if optional_file(path):
            yield path
            return


def cargo_configuration(context: Context) -> Iterator[Path]:
    root = context.project
    for folder in (root, *root.parents):
        yield from config_folder(folder / ".cargo")
    cargo_home = context.environment.get("CARGO_HOME")
    user_home = context.environment.get("HOME")
    if cargo_home:
        yield from config_folder(Path(cargo_home))
    elif user_home:
        yield from config_folder(Path(user_home) / ".cargo")


def metadata(context: Context, *, options: Iterable[str]) -> WorkspaceFields:
    found = invoked(context, argv=metadata_command(context, options=options))
    return raised(cargo_metadata(found))


def external_dependencies(context: Context, *, scratch: Path) -> Iterator[Path]:
    initial = metadata(context, options=("--no-deps",))
    locked = initial.get("workspace_root") / "Cargo.lock"
    if optional_file(locked):
        yield locked
    complete = metadata(
        context,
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
        raise FailureError(
            error=Malformed(
                message="Cargo workspace changed during input discovery"
            )
        )
    if not optional_file(locked):
        yield scratch / "Cargo.lock"
    yield from (
        entry.get("manifest_path").parent
        for entry in complete.get("packages")
        if entry.get("source") is None
    )
    yield from (
        path
        for entry in initial.get("packages")
        for spec in entry.get("dependencies")
        if (path := spec.get("path")) is not None
    )


@effect.catching(OSError)
async def directory_entries(folder: Path) -> OrderedSequence[Path]:
    names = await to_thread(listdir, folder)
    return FrozenList(
        folder / name for name in sorted(names) if name not in FOLDERS
    )


def package_files(folder: Path) -> Iterator[Path]:
    entries = raised(run(directory_entries(folder), core_limit=1))
    for item in entries:
        if item.is_symlink():
            raise OSError(str(item))
        match raised(run(file_kind(item), core_limit=1)):
            case FileKind.DIRECTORY:
                yield from package_files(item)
            case FileKind.REGULAR:
                yield item
            case _:
                raise OSError(str(item))


def outside(path: Path, *, root: Path) -> bool:
    absolute = raised(run(canonical(path), core_limit=1))
    return not absolute.is_relative_to(root)


def external_files(
    context: Context,
    *,
    root: Path,
    scratch: Path,
) -> Iterator[Path]:
    for path in FrozenOrderedSet(
        external_dependencies(context, scratch=scratch)
    ):
        match raised(run(file_kind(path), core_limit=1)):
            case FileKind.REGULAR:
                yield path
            case FileKind.DIRECTORY:
                if outside(path, root=root):
                    yield from package_files(path)
            case _:
                raise OSError(str(path))


def compiler_inputs(context: Context) -> Iterator[Input]:
    for command in (
        rustup("rustc", "-vV"),
        rustup("cargo", "--version"),
        ("rustup", "component", "list", "--toolchain", NIGHTLY, "--installed"),
        *(
            (("rustc", "-vV"), ("cargo", "--version"))
            if cargo_command(context) == ("cargo",)
            else ()
        ),
    ):
        found = invoked(context, argv=command)
        if found.status or not found.stdout.strip():
            raise FailureError(
                error=Malformed(message=f"failed compiler probe {command}")
            )
        yield Input(
            kind="compiler",
            name=" ".join(command),
            value=raised(utf8(found.stdout)),
        )


def path_name(path: Path, *, root: Path, scratch: Path) -> str:
    if path == scratch / "Cargo.lock":
        return "generated/Cargo.lock"
    return Path(relpath(path, root)).as_posix()


@result.catching(OSError, UnicodeError, FailureError, ValueError)
def key_in(scratch: Path, *, context: Context, taken: Snapshot) -> Key:
    root = taken.root
    files = FrozenOrderedSet((
        *external_files(context, root=root, scratch=scratch),
        *cargo_configuration(context),
    ))
    return Key(
        input_digest(
            FrozenList((
                *(
                    Input(
                        kind="source",
                        name=entry.path.as_posix(),
                        value=f"{entry.mode} {entry.blob}",
                    )
                    for entry in taken.worktree
                ),
                *environment(context),
                *compiler_inputs(context),
                *(
                    Input(
                        kind="config",
                        name=path_name(path, root=root, scratch=scratch),
                        value=file_hash(path),
                    )
                    for path in files
                ),
            ))
        )
    )


def prepared(
    scratch: Path,
    *,
    context: Context,
    taken: Snapshot,
) -> Effect[Key, Exception]:
    return threaded(partial(key_in, scratch, context=context, taken=taken))


def digest(context: Context) -> Key | None:
    match context.snapshot:
        case Ok(taken):
            inner = partial(prepared, context=context, taken=taken)
            match run(
                temp_directory(prefix="standards-cargo-key-") >> inner,
                core_limit=1,
            ):
                case Ok(key):
                    return key
                case _:
                    return None
        case _:
            return None


def workspace(context: Context) -> ProjectedPart:
    return ProjectedPart(scope=PartScope.WHOLE, digest=partial(digest, context))
