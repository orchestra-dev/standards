import re
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, Literal
from urllib.parse import parse_qs, urlsplit
lazy from collections.abc import Iterator, Mapping, Sequence

from checks.base.imports import source
from checks.base.modules import module_name
from checks.base.values import normalized, posix
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err, Result
lazy from checks.base.git_index import Entry, Snapshot
lazy from checks.base.sides import Side
lazy from std.schema import Malformed

from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.pyproject import (
    GitPin,
    GitSource,
    Pyproject,
    UvSource,
    WorkspaceSource,
    load_pyproject,
)

type Use = Literal["runtime", "dev"]

MANIFEST: Final = "pyproject.toml"

DISTRIBUTION: Final = re.compile(r"[-_.]+")
REQUIREMENT: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def distribution(name: str) -> str:
    return DISTRIBUTION.sub("-", name).lower()


def requirement(text: str) -> str:
    found = REQUIREMENT.match(text)
    return distribution(found.group()) if found else ""


def sourced(pyproject: Pyproject) -> Iterator[UvSource]:
    for entry in pyproject.tools.uv_sources:
        yield replace(entry, name=distribution(entry.name))


def inherited(
    member: Pyproject,
    *,
    root: Pyproject,
    folder: PurePosixPath,
) -> Pyproject:
    own = FrozenList(sourced(member))
    names = FrozenOrderedSet(entry.name for entry in own)
    shared = FrozenList(
        replace(entry, path=folder / entry.path)
        if entry.path is not None
        else entry
        for entry in sourced(root)
        if entry.name not in names
    )
    merged = FrozenList((*own, *shared))
    return replace(member, tools=replace(member.tools, uv_sources=merged))


def dependency_roots(
    pyproject: Pyproject,
    *,
    members: Mapping[str, str],
) -> FrozenList[str]:
    named = FrozenOrderedDict(
        (distribution(name), path) for name, path in members.items()
    )
    return FrozenList(
        root
        for entry in sourced(pyproject)
        for root in source_root(entry, member=named.get(entry.name))
    )


def git_sourced(pyproject: Pyproject) -> FrozenList[str]:
    return FrozenList(
        entry.name for entry in sourced(pyproject) if entry.git is GitSource.GIT
    )


def pinned(name: str, *, source: str) -> GitPin | None:
    found = urlsplit(source)
    if not found.fragment:
        return None
    subdirectory = parse_qs(found.query).get("subdirectory", ())
    return GitPin(
        name=distribution(name),
        commit=found.fragment,
        subdirectory=next(iter(subdirectory), ""),
    )


def git_manifest(pin: GitPin) -> str:
    return (PurePosixPath(pin.subdirectory) / MANIFEST).as_posix()


def workspace_sourced(pyproject: Pyproject) -> bool:
    return any(
        entry.workspace is WorkspaceSource.MEMBER
        for entry in sourced(pyproject)
    )


def source_root(entry: UvSource, *, member: str | None) -> Iterator[str]:
    if entry.path is not None:
        yield entry.path.as_posix()
    elif entry.workspace is WorkspaceSource.MEMBER and member is not None:
        yield member


def path_sources(pyproject: Pyproject) -> FrozenList[tuple[str, PurePosixPath]]:
    return FrozenList(
        (entry.name, entry.path)
        for entry in sourced(pyproject)
        if entry.path is not None
    )


def workspace_names(pyproject: Pyproject) -> FrozenList[str]:
    return FrozenList(
        entry.name
        for entry in sourced(pyproject)
        if entry.workspace is WorkspaceSource.MEMBER
    )


def use_of(loaded: Pyproject, *, name: str) -> Use | None:
    wanted = distribution(name)
    if wanted in map(requirement, loaded.dependencies):
        return "runtime"
    grouped = FrozenList(
        requirement(declared)
        for group in loaded.dependency_groups.values()
        for declared in group
    )
    return "dev" if wanted in grouped else None


def attribute_of(target: str) -> tuple[str, str]:
    module, _, attribute = target.partition(":")
    head, _, _ = attribute.partition(".")
    return module, head


def entry_points(pyproject: Pyproject) -> FrozenList[tuple[str, str]]:
    return FrozenList(
        (module, attribute)
        for group in pyproject.entry_points.values()
        for module, attribute in map(attribute_of, group.values())
        if attribute
    )


def entry_loaded(
    declared: Pyproject,
    *,
    paths: Sequence[str],
) -> FrozenList[tuple[str, str]]:
    found = entry_points(declared)
    return FrozenList(
        (posix(path), attribute)
        for path in paths
        for module, attribute in found
        if source(posix(path)).module == module_name(module)
    )


def folder_of(taken: Snapshot) -> str:
    return taken.prefix.rstrip("/") or "."


def inside(folder: str, *, path: str) -> str | None:
    if folder == ".":
        return path
    prefix = f"{folder}/"
    return path.removeprefix(prefix) if path.startswith(prefix) else None


def python_on(path: str | None, *, side: Side) -> bool:
    return path is not None and PYTHON_CODE.side(path) == side


def python_entries(
    taken: Snapshot,
    *,
    folder: str,
    side: Side,
) -> FrozenList[Entry]:
    return FrozenList(
        entry
        for entry in taken.worktree
        if python_on(inside(folder, path=entry.path), side=side)
    )


def manifest_folders(taken: Snapshot, *, folder: str) -> FrozenList[str]:
    found = FrozenList(
        str(PurePosixPath(entry.path).parent)
        for entry in taken.worktree
        if PurePosixPath(entry.path).name == MANIFEST
    )
    return FrozenList(other for other in found if other != folder)


def reaches(
    declared: Pyproject,
    *,
    dependent: str,
    folder: str,
    name: str,
) -> bool:
    wanted = distribution(name)
    return wanted in workspace_names(declared) or any(
        found == wanted and normalized(f"{dependent}/{path}") == folder
        for found, path in path_sources(declared)
    )


def dependent_use(
    declared: Result[Pyproject, Malformed] | None,
    *,
    dependent: str,
    folder: str,
    name: str,
) -> Use | None:
    loaded = load_pyproject(declared)
    if isinstance(loaded, Err) or not reaches(
        loaded.value,
        dependent=dependent,
        folder=folder,
        name=name,
    ):
        return None
    return use_of(loaded.value, name=name)


def called_side(use: Use) -> Side:
    return "sources" if use == "runtime" else "tests"


def own_callers(taken: Snapshot, *, side: Side) -> FrozenList[Entry]:
    if side != "tests":
        return FrozenList()
    return python_entries(taken, folder=folder_of(taken), side="sources")
