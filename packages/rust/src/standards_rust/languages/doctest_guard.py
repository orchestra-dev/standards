from functools import partial
from json import dumps
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Final, Literal, Never, NewType, NotRequired, TypedDict, final
lazy from collections.abc import Callable, Iterable, Iterator

from checks.base.ast_grep import ByteRange, Match
from checks.base.git_index import GitFailure, project_entries
from checks.runtime.git import Repository, repository
from checks.runtime.keying import Input, case_text
from std import blocking
from std.codec import JsonValue, Recoverable, Toml, TomlValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
    grouped,
    tally,
)
from std.effect import Effect, Steps, do
from std.files import file_stat, read, resolved_path
from std.record import stateful
from std.result import Ok, catching
from std.stream import each
lazy from checks.base.git_index import Entry, Taken
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_rust.rules.resolved import ArtifactKind, TargetKind
lazy from standards_rust.rules.resolved import Report

RULE: Final = "cfg-predicate"
GUARD: Final = "#![cfg(not(doctest))]"
GUARD_RANGE: Final = ByteRange(start=0, end=len(GUARD))
LIBRARY_KINDS: Final = FrozenOrderedSet((
    "lib",
    "rlib",
    "dylib",
    "cdylib",
    "staticlib",
))
REGULAR_MODES: Final = FrozenOrderedSet(("100644", "100755"))


type ReadText = Callable[[Path], Effect[str | None]]


CargoPackageId = NewType("CargoPackageId", str)


class DependencyFields(TypedDict, extra_items=JsonValue):
    path: NotRequired[Path | None]


class WorkspaceTarget(TypedDict, extra_items=JsonValue):
    src_path: Path
    kind: FrozenList[str]
    doctest: NotRequired[Recoverable[bool]]


class PackageFields(TypedDict, extra_items=JsonValue):
    name: NotRequired[Recoverable[str]]
    targets: NotRequired[Recoverable[FrozenList[WorkspaceTarget]]]
    manifest_path: Path
    source: str | None
    dependencies: FrozenList[DependencyFields]
    id: CargoPackageId
    features: FrozenOrderedDict[str, FrozenList[str]]


class WorkspaceFields(TypedDict, extra_items=JsonValue):
    packages: FrozenList[PackageFields]
    workspace_members: FrozenList[CargoPackageId]
    workspace_root: Path


@final
@stateful
class WorkspaceAnalysis:
    workspace: WorkspaceFields
    reports: FrozenList[Report]
    artifacts: FrozenList[CargoArtifact]


class CargoRecord(TypedDict, extra_items=JsonValue):
    reason: str


class CargoTarget(TypedDict, extra_items=JsonValue):
    src_path: Path
    kind: NotRequired[Recoverable[FrozenList[str]]]
    doctest: NotRequired[Recoverable[bool]]


class CargoProfile(TypedDict, extra_items=JsonValue):
    test: bool


class CargoArtifact(TypedDict, extra_items=JsonValue):
    reason: Literal["compiler-artifact"]
    package_id: CargoPackageId
    manifest_path: Path
    target: CargoTarget
    profile: CargoProfile
    fresh: Literal[False]
    features: FrozenList[str]


class LibraryFields(TypedDict, total=False, extra_items=TomlValue):
    path: Path
    doctest: bool


class ManifestFields(TypedDict, total=False, extra_items=TomlValue):
    lib: LibraryFields


@final
@stateful
class DeclaredTarget:
    source: Path
    original_source: Path
    manifest: Path
    package: str
    package_id: CargoPackageId
    kinds: FrozenList[str]
    doctest: bool | None


@final
@stateful
class CargoTargets:
    root: Path
    targets: FrozenList[DeclaredTarget]


def workspace_packages(
    workspace: WorkspaceFields,
) -> OrderedSequence[PackageFields]:
    members = FrozenOrderedSet(workspace.get("workspace_members"))
    packages = FrozenList(
        entry
        for entry in workspace.get("packages")
        if entry.get("id") in members
    )
    if (
        not members
        or len(members) != len(workspace.get("workspace_members"))
        or len(packages) != len(members)
        or FrozenOrderedSet(entry.get("id") for entry in packages) != members
    ):
        return FrozenList()
    return packages


def package_targets(entry: PackageFields) -> Iterator[DeclaredTarget]:
    manifest = entry.get("manifest_path")
    return (
        DeclaredTarget(
            source=target.get("src_path"),
            original_source=target.get("src_path"),
            manifest=manifest,
            package=entry.get("name") or "",
            package_id=entry.get("id"),
            kinds=target.get("kind"),
            doctest=target.get("doctest"),
        )
        for target in entry.get("targets") or FrozenList()
    )


@catching(OSError, ValueError)
def cargo_targets(workspace: WorkspaceFields) -> CargoTargets | None:
    root = workspace.get("workspace_root")
    packages = workspace_packages(workspace)
    if (
        not root.is_absolute()
        or not packages
        or any(not entry.get("targets") for entry in packages)
    ):
        return None
    targets = FrozenList(
        target for entry in packages for target in package_targets(entry)
    )
    if any(
        not target.source.is_absolute()
        or not target.manifest.is_absolute()
        or not target.package
        or not target.kinds
        for target in targets
    ):
        return None
    return CargoTargets(
        root=root.resolve(strict=True),
        targets=FrozenList(
            DeclaredTarget(
                source=target.source.resolve(strict=True),
                original_source=target.original_source,
                manifest=target.manifest,
                package=target.package,
                package_id=target.package_id,
                kinds=target.kinds,
                doctest=target.doctest,
            )
            for target in targets
        ),
    )


def key_inputs(described: CargoTargets, *, root: Path) -> Iterator[Input]:
    return (
        Input(
            kind="cargo-target",
            name=target.manifest.relative_to(root, walk_up=True).as_posix(),
            value=dumps((
                target.source.relative_to(root, walk_up=True).as_posix(),
                target.original_source.relative_to(
                    root, walk_up=True
                ).as_posix(),
                target.package,
                repr(target.kinds),
                target.doctest,
            )),
        )
        for target in described.targets
    )


def first_attribute(match: Match) -> bool:
    return match.rule == RULE and match.line == 1 and match.column == 0


def candidate(match: Match) -> bool:
    return (
        first_attribute(match)
        and match.byte_range == GUARD_RANGE
        and match.text == GUARD
    )


def kept_findings(
    matches: OrderedSequence[Match],
    *,
    admitted: OrderedSet[PurePosixPath],
) -> OrderedSequence[Match]:
    if not admitted:
        return matches
    positions = tally(row.path for row in matches if first_attribute(row))
    unique = FrozenOrderedSet(
        path for path in admitted if positions.get(path) == 1
    )
    return FrozenList(
        row for row in matches if row.path not in unique or not candidate(row)
    )


@do
def regular_bytes(path: Path) -> Steps[bytes | None, Never]:
    match (yield from (path >> resolved_path).merged()):
        case Path() as canonical if canonical == path:
            pass
        case _:
            return None
    match (yield from (path >> file_stat(follow_symlinks=False)).merged()):
        case OSError():
            return None
        case stat if not S_ISREG(stat.st_mode):
            return None
        case _:
            pass
    match (yield from (path >> read(bytes)).merged()):
        case bytes() as current:
            return current
        case _:
            return None


@do
def current_text(
    path: Path,
    *,
    repo: Repository,
    project: Path,
    entries: OrderedMapping[PurePosixPath, Entry],
) -> Steps[str | None, Never]:
    if not path.is_relative_to(project):
        return None
    relative = path.relative_to(project).as_posix()
    entry = entries.get(PurePosixPath(relative))
    if entry is None or entry.mode not in REGULAR_MODES:
        return None
    current = yield from regular_bytes(path)
    previous = yield from blocking.call(
        partial(case_text, repo, blob=entry.blob)
    ).merged()
    match current, previous:
        case bytes(), str() as text if current == text.encode():
            return text
        case _:
            return None


@catching(OSError, ValueError)
def disabled_library(manifest: str, *, target: DeclaredTarget) -> bool:
    match Toml(ManifestFields).parse(manifest):
        case Ok(found):
            library = found.get("lib", LibraryFields())
        case _:
            return False
    source = target.manifest.parent / library.get("path", Path("src/lib.rs"))
    return (
        library.get("doctest") is False
        and source.resolve(strict=True) == target.source
    )


def compiled_library(
    target: DeclaredTarget,
    *,
    reports: Iterable[Report],
) -> bool:
    source = PurePosixPath(target.source.as_posix())
    manifest = PurePosixPath(target.manifest.as_posix())
    roots = FrozenList(
        report for report in reports if report.target.source == source
    )
    return any(
        report.target.profile is TargetKind.BUILD
        and report.artifact is ArtifactKind.LIBRARY
        for report in roots
    ) and all(
        report.target.manifest == manifest
        and report.package == target.package
        and source in report.files
        and report.artifact is not None
        and (
            report.target.profile is TargetKind.TEST
            or report.artifact is ArtifactKind.LIBRARY
        )
        for report in roots
    )


@catching(OSError, ValueError)
def artifacts_by_root(
    rows: OrderedSequence[CargoArtifact],
) -> OrderedMapping[Path, FrozenList[CargoArtifact]]:
    return grouped(rows, by=artifact_root)


def artifact_root(row: CargoArtifact) -> Path:
    target = row.get("target")
    source = target.get("src_path")
    if not source.is_absolute():
        error = ValueError("Cargo artifact has no absolute root")
        raise error
    return source.resolve(strict=True)


def identifies_target(row: CargoArtifact, *, target: DeclaredTarget) -> bool:
    artifact = row.get("target")
    kinds = FrozenOrderedSet(artifact.get("kind") or ())
    return (
        row.get("package_id") == target.package_id
        and row.get("manifest_path") == target.manifest
        and kinds == FrozenOrderedSet(target.kinds)
        and artifact.get("doctest") is False
        and artifact.get("src_path") == target.original_source
    )


def is_build(row: CargoArtifact) -> bool:
    profile = row.get("profile")
    return not profile.get("test")


def artifact_agrees(
    target: DeclaredTarget,
    *,
    by_root: OrderedMapping[Path, FrozenList[CargoArtifact]],
) -> bool:
    rows = by_root.get(target.source, FrozenList())
    return (
        bool(rows)
        and any(map(is_build, rows))
        and all(identifies_target(row, target=target) for row in rows)
    )


def eligible_root(
    target: DeclaredTarget,
    *,
    roots: OrderedMapping[Path, int],
    reports: OrderedSequence[Report],
    artifacts: OrderedMapping[Path, FrozenList[CargoArtifact]],
) -> bool:
    kinds = FrozenOrderedSet(target.kinds)
    return (
        roots.get(target.source) == 1
        and target.original_source == target.source
        and target.doctest is False
        and kinds <= LIBRARY_KINDS
        and compiled_library(target, reports=reports)
        and artifact_agrees(target, by_root=artifacts)
    )


@do
def verified_guards(
    *,
    analysis: WorkspaceAnalysis,
    project: Path,
    snapshot: Taken,
    paths: OrderedSet[PurePosixPath],
) -> Steps[OrderedSet[PurePosixPath], Never]:
    if not paths:
        return FrozenOrderedSet()
    targets = yield from blocking.call(
        partial(cargo_targets, analysis.workspace)
    ).merged()
    match targets:
        case CargoTargets() as declared if declared.root == project:
            pass
        case _:
            return FrozenOrderedSet()
    read_artifacts = partial(artifacts_by_root, analysis.artifacts)
    match (yield from blocking.call(read_artifacts).merged()):
        case OSError() | ValueError():
            return FrozenOrderedSet()
        case artifacts:
            pass
    roots = tally(target.source for target in declared.targets)
    requested = FrozenOrderedSet(project / path for path in paths)
    candidates = FrozenList(
        target
        for target in declared.targets
        if target.source in requested
        and eligible_root(
            target, roots=roots, reports=analysis.reports, artifacts=artifacts
        )
    )
    if not candidates:
        return FrozenOrderedSet()
    verified = yield from tracked_guards(
        project=project,
        snapshot=snapshot,
        declared=declared,
        candidates=candidates,
    )
    return verified


@do
def tracked_guards(
    *,
    project: Path,
    snapshot: Taken,
    declared: CargoTargets,
    candidates: OrderedSequence[DeclaredTarget],
) -> Steps[OrderedSet[PurePosixPath], Never]:
    match (yield from blocking.call(partial(repository, project)).merged()):
        case GitFailure():
            return FrozenOrderedSet()
        case repo:
            pass
    entries = FrozenOrderedDict(
        (entry.path, entry) for entry in project_entries(snapshot)
    )
    text = partial(current_text, repo=repo, project=project, entries=entries)
    manifests = FrozenOrderedSet((
        project / "Cargo.toml",
        *(target.manifest for target in declared.targets),
    ))
    manifest = partial(manifest_entry, read_text=text)
    read_manifests = yield from (Ok(manifests) >> each(manifest, at_once=1))
    if any(value is None for _, value in read_manifests):
        return FrozenOrderedSet()
    manifests_by_path = FrozenOrderedDict(read_manifests)
    library = partial(
        checked_guard,
        manifests=manifests_by_path,
        read_text=text,
        project=project,
    )
    verified = yield from (Ok(candidates) >> each(library, at_once=1))
    return FrozenOrderedSet(path for path in verified if path is not None)


@do
def manifest_entry(
    path: Path,
    *,
    read_text: ReadText,
) -> Steps[tuple[Path, str | None], Never]:
    text = yield from read_text(path)
    return path, text


@do
def checked_guard(
    target: DeclaredTarget,
    *,
    manifests: OrderedMapping[Path, str | None],
    read_text: ReadText,
    project: Path,
) -> Steps[PurePosixPath | None, Never]:
    match manifests.get(target.manifest):
        case str() as manifest:
            pass
        case _:
            return None
    disabled = yield from blocking.call(
        partial(disabled_library, manifest, target=target)
    ).merged()
    if disabled is not True:
        return None
    text = yield from read_text(target.source)
    if text is None or not leads_with_guard(text):
        return None
    return relative_path(target.source, project=project)


def relative_path(path: Path, *, project: Path) -> PurePosixPath:
    return PurePosixPath(path.relative_to(project).as_posix())


def leads_with_guard(text: str) -> bool:
    return text == GUARD or text.startswith((GUARD + "\n", GUARD + "\r\n"))
