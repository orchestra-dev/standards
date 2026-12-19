from asyncio import to_thread
from functools import partial
from os import listdir
from pathlib import Path
from typing import Final, NotRequired, TypedDict, assert_never
lazy from collections.abc import Iterator

from checks.plan.units import PartScope, ProjectedPart
from checks.runtime.keying import Input, file_hash, input_digest
from checks.runtime.process import invoked
from librarian.core.keys import Key
from std.codec import as_type, json
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.effect import catching
from std.files import FileKind, file_kind
from std.result import Err, Ok
from std.runtime import run
lazy from checks.plan.declaration import Context

from standards_rust.languages.resolved import (
    NIGHTLY,
    canonical,
    cargo_command,
    is_file,
    rustup,
)


class Dependency(TypedDict, extra_items=json.Value):
    path: NotRequired[Path | None]


class Package(TypedDict, extra_items=json.Value):
    manifest_path: Path
    source: str | None
    dependencies: FrozenList[Dependency]


class Metadata(TypedDict, extra_items=json.Value):
    packages: FrozenList[Package]
    workspace_root: Path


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


def config_folder(folder: Path) -> Iterator[Path]:
    for name in ("config", "config.toml"):
        path = folder / name
        if is_file(path):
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


def metadata(
    context: Context, *, options: OrderedSequence[str]
) -> Metadata | None:
    result = invoked(
        context,
        argv=(
            *cargo_command(context),
            "metadata",
            "--format-version=1",
            *options,
        ),
    )
    if result.status:
        return None
    match json.decode(result.stdout.decode()) >> as_type[Metadata]:
        case Ok(document):
            return document
        case _:
            return None


def external_dependencies(context: Context) -> Iterator[Path]:
    initial = metadata(context, options=FrozenList(("--no-deps",)))
    if initial is None:
        return
    locked = initial.get("workspace_root") / "Cargo.lock"
    if is_file(locked):
        yield locked
        resolved = metadata(
            context,
            options=FrozenList(("--locked", "--offline", "--all-features")),
        )
        if resolved is not None:
            yield from (
                entry.get("manifest_path").parent
                for entry in resolved.get("packages")
                if entry.get("source") is None
            )
    yield from (
        path
        for entry in initial.get("packages")
        for spec in entry.get("dependencies")
        if (path := spec.get("path")) is not None
    )


@catching(OSError)
async def directory_entries(folder: Path) -> OrderedSequence[Path]:
    names = await to_thread(listdir, folder)
    return FrozenList(
        folder / name for name in sorted(names) if name not in FOLDERS
    )


def package_files(folder: Path) -> Iterator[Path]:
    match found := run(directory_entries(folder), core_limit=1):
        case Err(error):
            raise error
        case Ok(entries):
            pass
        case _:
            assert_never(found)
    for item in entries:
        if item.is_symlink():
            continue
        match run(file_kind(item), core_limit=1):
            case Ok(FileKind.DIRECTORY):
                yield from package_files(item)
            case Ok(FileKind.REGULAR):
                yield item
            case _:
                pass


def outside(path: Path, *, root: Path) -> bool:
    match found := run(canonical(path), core_limit=1):
        case Ok(absolute):
            return not absolute.is_relative_to(root)
        case Err(error):
            raise error
        case _:
            assert_never(found)


def external_files(context: Context, *, root: Path) -> Iterator[Path]:
    for path in FrozenOrderedSet(external_dependencies(context)):
        match run(file_kind(path), core_limit=1):
            case Ok(FileKind.REGULAR):
                yield path
            case Ok(FileKind.DIRECTORY) if outside(path, root=root):
                yield from package_files(path)
            case _:
                pass


def relevant_files(context: Context, *, root: Path) -> Iterator[Path]:
    yield from external_files(context, root=root)
    yield from cargo_configuration(context)


def compiler_inputs(context: Context) -> Iterator[Input]:
    for command in (
        rustup("rustc", "-vV"),
        rustup("cargo", "--version"),
        ("rustup", "component", "list", "--toolchain", NIGHTLY, "--installed"),
    ):
        result = invoked(context, argv=command)
        yield Input(
            kind="compiler",
            name=" ".join(command),
            value=result.stdout.decode(),
        )


def digest(context: Context) -> Key | None:
    match context.snapshot:
        case Ok(taken):
            root = taken.root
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
                                name=path.name,
                                value=file_hash(path),
                            )
                            for path in FrozenOrderedSet(
                                relevant_files(context, root=root)
                            )
                        ),
                    ))
                )
            )
        case _:
            return None


def workspace(context: Context) -> ProjectedPart:
    return ProjectedPart(scope=PartScope.WHOLE, digest=partial(digest, context))
