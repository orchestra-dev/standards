import re
from pathlib import PurePosixPath
from typing import Final, Literal
from urllib.parse import parse_qs, urlsplit
lazy from collections.abc import Iterable, Iterator

from checks.base.imports import source
from checks.base.modules import module_name
from checks.base.values import normalized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, to
from std.result import Ok, Result
lazy from checks.base.git_index import Entry, Snapshot
lazy from checks.base.sides import Side
lazy from std.schema import Malformed

from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.pyproject import (
    GitPin,
    Pyproject,
    PythonTools,
    UvOrigin,
    UvSource,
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
        yield amend(entry, to(UvSource, name=distribution(entry.name)))


def inherited(
    member: Pyproject,
    *,
    root: Pyproject,
    folder: PurePosixPath,
) -> Pyproject:
    own = FrozenList.of(sourced(member))
    names = FrozenOrderedSet.of(entry.name for entry in own)
    shared = FrozenList.of(
        amend(entry, to(UvSource, path=folder / entry.path))
        if entry.path is not None
        else entry
        for entry in sourced(root)
        if entry.name not in names
    )
    merged = FrozenList(*own, *shared)
    return amend(
        member,
        to(
            Pyproject,
            tools=amend(member.tools, to(PythonTools, uv_sources=merged)),
        ),
    )


def dependency_roots(
    pyproject: Pyproject,
    *,
    members: OrderedMapping[str, PurePosixPath],
) -> Iterator[PurePosixPath]:
    named = FrozenOrderedDict.of_pairs(
        (distribution(name), path) for name, path in members.items()
    )
    return (
        root
        for entry in sourced(pyproject)
        for root in source_root(entry, member=named.get(entry.name))
    )


def git_sourced(pyproject: Pyproject) -> OrderedSequence[str]:
    return FrozenList.of(
        entry.name
        for entry in sourced(pyproject)
        if UvOrigin.GIT in entry.origins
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


def git_manifest(pin: GitPin) -> PurePosixPath:
    return PurePosixPath(pin.subdirectory) / MANIFEST


def workspace_sourced(pyproject: Pyproject) -> bool:
    return any(
        UvOrigin.WORKSPACE in entry.origins for entry in sourced(pyproject)
    )


def source_root(
    entry: UvSource,
    *,
    member: PurePosixPath | None,
) -> Iterator[PurePosixPath]:
    if entry.path is not None:
        yield entry.path
    elif UvOrigin.WORKSPACE in entry.origins and member is not None:
        yield member


def path_sources(pyproject: Pyproject) -> Iterator[tuple[str, PurePosixPath]]:
    return (
        (entry.name, entry.path)
        for entry in sourced(pyproject)
        if entry.path is not None
    )


def workspace_names(pyproject: Pyproject) -> Iterator[str]:
    return (
        entry.name
        for entry in sourced(pyproject)
        if UvOrigin.WORKSPACE in entry.origins
    )


def use_of(loaded: Pyproject, *, name: str) -> Use | None:
    wanted = distribution(name)
    if wanted in map(requirement, loaded.dependencies):
        return "runtime"
    grouped = FrozenList.of(
        requirement(declared)
        for group in loaded.dependency_groups.values()
        for declared in group
    )
    return "dev" if wanted in grouped else None


def attribute_of(target: str) -> tuple[str, str]:
    module, _, attribute = target.partition(":")
    head, _, _ = attribute.partition(".")
    return module, head


def entry_points(pyproject: Pyproject) -> Iterator[tuple[str, str]]:
    return (
        (module, attribute)
        for group in pyproject.entry_points.values()
        for module, attribute in map(attribute_of, group.values())
        if attribute
    )


def entry_loaded(
    declared: Pyproject,
    *,
    paths: Iterable[PurePosixPath],
) -> Iterator[tuple[PurePosixPath, str]]:
    found = FrozenList.of(entry_points(declared))
    return (
        (path, attribute)
        for path in paths
        for module, attribute in found
        if source(path).module == module_name(module)
    )


def folder_of(taken: Snapshot) -> PurePosixPath:
    return PurePosixPath(taken.prefix)


def inside(
    folder: PurePosixPath,
    *,
    path: PurePosixPath,
) -> PurePosixPath | None:
    return path.relative_to(folder) if path.is_relative_to(folder) else None


def python_on(path: PurePosixPath | None, *, side: Side) -> bool:
    return path is not None and PYTHON_CODE.side(path) == side


def python_entries(
    taken: Snapshot,
    *,
    folder: PurePosixPath,
    side: Side,
) -> Iterator[Entry]:
    return (
        entry
        for entry in taken.worktree
        if python_on(inside(folder, path=entry.path), side=side)
    )


def manifest_folders(
    taken: Snapshot,
    *,
    folder: PurePosixPath,
) -> Iterator[PurePosixPath]:
    return (
        parent
        for entry in taken.worktree
        if entry.path.name == MANIFEST
        if (parent := entry.path.parent) != folder
    )


def reaches(
    declared: Pyproject,
    *,
    dependent: PurePosixPath,
    folder: PurePosixPath,
    name: str,
) -> bool:
    def target(path: PurePosixPath) -> PurePosixPath:
        joined = (dependent / path).as_posix()
        return PurePosixPath(normalized(joined))

    wanted = distribution(name)
    return wanted in workspace_names(declared) or any(
        found == wanted and target(path) == folder
        for found, path in path_sources(declared)
    )


def dependent_use(
    declared: Result[Pyproject, Malformed] | None,
    *,
    dependent: PurePosixPath,
    folder: PurePosixPath,
    name: str,
) -> Use | None:
    match load_pyproject(declared):
        case Ok(project) if reaches(
            project,
            dependent=dependent,
            folder=folder,
            name=name,
        ):
            return use_of(project, name=name)
        case _:
            return None


def called_side(use: Use) -> Side:
    return "sources" if use == "runtime" else "tests"


def own_callers(taken: Snapshot, *, side: Side) -> Iterator[Entry]:
    if side != "tests":
        return iter(())
    return python_entries(taken, folder=folder_of(taken), side="sources")
