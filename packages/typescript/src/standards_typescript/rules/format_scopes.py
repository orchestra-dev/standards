import re
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable

from checks.base.package_json import (
    MANIFEST,
    MANIFEST_PATH,
    Manifests,
    PackageManifest,
    load_package_json,
)
from checks.base.values import matches
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import field, record
from std.result import Err, Result, collected
from std.schema import Malformed
lazy from checks.base.git_index import File

WHOLE: Final = "."
LITERAL_OR_SINGLE_WILDCARD: Final = re.compile(r"(?:[A-Za-z0-9_.@-]+|\*)$")
UNSAFE_ARGUMENT: Final = re.compile(r"[*?\[\]{}\\]|^[-!]")
SCRIPTS: Final = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
CONFIGS: Final = (".oxfmtrc.json", ".oxfmtrc.jsonc")


def independently_formatted(path: PurePosixPath) -> bool:
    return path.name.endswith(SCRIPTS)


def pattern_supported(pattern: str) -> bool:
    return all(
        part not in {".", ".."} and LITERAL_OR_SINGLE_WILDCARD.fullmatch(part)
        for part in pattern.split("/")
    )


def workspace_manifest(file: File, *, patterns: OrderedSequence[str]) -> bool:
    directory = file.path.parent
    return (
        file.path.name == MANIFEST
        and directory != PurePosixPath()
        and any(matches(directory, glob=pattern) for pattern in patterns)
    )


def member_manifests(
    files: OrderedSequence[File],
    *,
    manifest: Result[PackageManifest, Malformed] | None,
) -> OrderedSequence[PurePosixPath]:
    if any(
        file.mode not in {"100644", "100755"}
        or file.path.as_posix() in CONFIGS
        or UNSAFE_ARGUMENT.search(file.path.as_posix())
        for file in files
    ):
        return FrozenList()
    if not any(file.path == MANIFEST_PATH for file in files):
        return FrozenList()
    match loaded := load_package_json(manifest):
        case Err():
            return FrozenList()
        case _:
            patterns = FrozenList.of(
                pattern.removeprefix("./").removesuffix("/")
                for pattern in loaded.value.workspaces
            )
            if not patterns or not all(map(pattern_supported, patterns)):
                return FrozenList()
    return FrozenList.of(
        file.path
        for file in files
        if workspace_manifest(file, patterns=patterns)
    )


def scopes(
    files: OrderedSequence[File],
    *,
    manifests: Manifests,
) -> FrozenList[str]:
    candidates = member_manifests(files, manifest=manifests.get(MANIFEST_PATH))
    directories = FrozenList.of(path.parent for path in candidates)
    if any(
        part.startswith(".") or part == "node_modules"
        for directory in directories
        for part in directory.parts
    ):
        return FrozenList()
    match loaded := collected(
        FrozenList.of(
            load_package_json(manifests.get(path)) for path in candidates
        ),
    ):
        case Err():
            return FrozenList()
        case _:
            names = FrozenList.of(found.name for found in loaded.value)
    if not all(names) or len(FrozenOrderedSet.of(names)) != len(names):
        return FrozenList()
    return FrozenList.of(map(str, directories))


def owner(path: PurePosixPath, *, scopes: Iterable[str]) -> str:
    return max(
        (scope for scope in scopes if PurePosixPath(scope) in path.parents),
        default=WHOLE,
    )


def selected_paths(
    paths: Iterable[PurePosixPath],
    *,
    owners: OrderedMapping[PurePosixPath, str],
    selected: Iterable[str],
) -> OrderedSequence[PurePosixPath]:
    wanted = FrozenOrderedSet.of(selected)
    if not wanted:
        return FrozenList.of(paths)
    return FrozenList.of(
        path
        for path in paths
        if (owner := owners.get(path)) is None or owner in wanted
    )


def config_flags(
    configs: OrderedSequence[str],
    *,
    standard: str,
) -> FrozenList[str]:
    return FrozenList.of(() if configs else (f"--config={standard}",))


@final
@record
class Formatting:
    scopes: FrozenList[str] = field(default_factory=FrozenList)
    owners: FrozenOrderedDict[PurePosixPath, str] = field(
        default_factory=FrozenOrderedDict,
    )


def workspace_format(
    files: OrderedSequence[File],
    *,
    manifests: Manifests,
) -> Formatting:
    found = scopes(files, manifests=manifests)
    if not found:
        return Formatting()
    scripts = FrozenList.of(
        file for file in files if independently_formatted(file.path)
    )
    owners = FrozenOrderedDict.of_pairs(
        (file.path, owner(file.path, scopes=found)) for file in scripts
    )
    return Formatting(
        scopes=FrozenList.of(
            scope
            for scope in (WHOLE, *found)
            if scope != WHOLE or WHOLE in owners.values()
        ),
        owners=owners,
    )
