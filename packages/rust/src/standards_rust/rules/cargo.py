from dataclasses import field
from enum import Enum
from json import dumps
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.schema import FrozenJsonValue, Records, Schema, Wanted, decoded
from checks.base.values import normalized, reach
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed

LIBRARY_KINDS: Final = FrozenOrderedSet(("lib", "rlib"))


@final
@record
class Package:
    name: str
    path: PurePosixPath
    dependencies: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class Library:
    name: str
    root: PurePosixPath
    source: PurePosixPath

    def holds(self, file: PurePosixPath) -> bool:
        return file.suffix == ".rs" and file.is_relative_to(self.root.parent)


def normalized_path(text: str) -> PurePosixPath:
    return PurePosixPath(normalized(text))


def relative(path: PurePosixPath, *, root: PurePosixPath) -> PurePosixPath:
    whole = normalized_path(path.as_posix())
    base = normalized_path(root.as_posix())
    return whole.relative_to(base) if whole.is_relative_to(base) else whole


def folder(path: PurePosixPath) -> PurePosixPath:
    return normalized_path(path.as_posix()).parent


@final
@record(unknown="ignore")
class TargetPayload:
    name: str | None = None
    src_path: PurePosixPath
    kind: FrozenList[str] = FrozenList()


@final
@record(unknown="ignore")
class CargoDependency:
    path: PurePosixPath | None = None


@final
@record(unknown="ignore")
class StandardsMetadata:
    layer: FrozenJsonValue = None


@final
@record(unknown="ignore")
class PackageMetadata:
    standards: StandardsMetadata = StandardsMetadata()


@final
@record(unknown="ignore")
class PackagePayload:
    name: str
    manifest_path: PurePosixPath
    targets: FrozenList[TargetPayload] = FrozenList()
    dependencies: FrozenList[CargoDependency] = FrozenList()
    metadata: PackageMetadata | None = None
    publish: FrozenList[str] | None = None


@final
@record(unknown="ignore")
class MetadataPayload:
    workspace_root: str = ""
    target_directory: str | None = None
    packages: FrozenList[PackagePayload] = FrozenList()


@final
@record
class Target:
    name: str | None
    source: PurePosixPath
    kinds: FrozenList[str]


@final
@record
class CoreLayer: ...


@final
@record
class ShellLayer: ...


@final
@record
class UndeclaredLayer: ...


@final
@record
class InvalidLayer:
    value: str


type CargoLayer = CoreLayer | ShellLayer | UndeclaredLayer | InvalidLayer


class Publication(Enum):
    PUBLISHABLE = "publishable"
    PRIVATE = "private"


@final
@record
class CargoPackage:
    name: str
    manifest: PurePosixPath
    targets: FrozenList[Target]
    dependency_paths: FrozenList[PurePosixPath]
    layer: CargoLayer
    publication: Publication = Publication.PUBLISHABLE


@final
@record
class CargoMetadata:
    root: PurePosixPath
    target_directory: PurePosixPath | None
    packages: FrozenList[CargoPackage]


def package_of(payload: PackagePayload) -> CargoPackage:
    match (
        declared := payload.metadata.standards.layer
        if payload.metadata
        else None
    ):
        case "core":
            layer = CoreLayer()
        case "shell":
            layer = ShellLayer()
        case None:
            layer = UndeclaredLayer()
        case _:
            layer = InvalidLayer(value=dumps(declared, default=dict))
    return CargoPackage(
        name=payload.name,
        manifest=payload.manifest_path,
        targets=FrozenList(
            Target(
                name=target.name,
                source=target.src_path,
                kinds=FrozenList(target.kind),
            )
            for target in payload.targets
        ),
        dependency_paths=FrozenList(
            dependency.path
            for dependency in payload.dependencies
            if dependency.path is not None
        ),
        layer=layer,
        publication=Publication.PUBLISHABLE
        if payload.publish is None or payload.publish
        else Publication.PRIVATE,
    )


def metadata_of(
    document: Result[MetadataPayload, Malformed] | None,
) -> Result[CargoMetadata, Malformed]:
    match document:
        case Err():
            return Err(document.error)
        case None:
            return Ok(metadata_from(MetadataPayload()))
        case _:
            return Ok(metadata_from(document.value))


def metadata_from(payload: MetadataPayload) -> CargoMetadata:
    return CargoMetadata(
        root=normalized_path(payload.workspace_root),
        target_directory=normalized_path(payload.target_directory)
        if payload.target_directory is not None
        else None,
        packages=FrozenList(map(package_of, payload.packages)),
    )


def is_library(target: Target) -> bool:
    return any(kind in LIBRARY_KINDS for kind in target.kinds)


def library_at(
    package: CargoPackage,
    *,
    root: PurePosixPath,
    source: PurePosixPath,
) -> Library:
    return Library(
        name=package.name,
        root=relative(source, root=root),
        source=normalized_path(source.as_posix()),
    )


def library_of(
    package: CargoPackage,
    *,
    root: PurePosixPath,
) -> Iterator[Library]:
    return (
        library_at(package, root=root, source=target.source)
        for target in filter(is_library, package.targets)
    )


def target_kinds(package: CargoPackage) -> OrderedSet[str]:
    return FrozenOrderedSet(
        kind for target in package.targets for kind in target.kinds
    )


def unpublished_libraries(metadata: CargoMetadata) -> OrderedSequence[str]:
    return FrozenList(
        package.name
        for package in metadata.packages
        if any(map(is_library, package.targets))
        and package.publication is Publication.PRIVATE
    )


def package_roots(metadata: CargoMetadata) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (package.name, package_root(package, root=metadata.root))
        for package in metadata.packages
    )


def package_root(package: CargoPackage, *, root: PurePosixPath) -> str:
    found = relative(folder(package.manifest), root=root)
    return found.as_posix() if found.parts else ""


def core_packages(packages: Iterable[CargoPackage]) -> Iterator[CargoPackage]:
    return (
        package
        for package in packages
        if any(map(is_library, package.targets))
        and not isinstance(package.layer, ShellLayer)
    )


def folders_of(
    packages: Iterable[CargoPackage],
) -> Iterator[tuple[CargoPackage, PurePosixPath]]:
    return ((package, folder(package.manifest)) for package in packages)


def members_of(
    folders: OrderedSequence[tuple[CargoPackage, PurePosixPath]],
    *,
    root: PurePosixPath,
) -> Iterator[Package]:
    names = FrozenOrderedDict((found, member.name) for member, found in folders)

    def dependencies(member: CargoPackage) -> Iterator[str]:
        for source in member.dependency_paths:
            path = normalized_path(source.as_posix())
            if (name := names.get(path)) is not None:
                yield name

    return (
        Package(
            name=member.name,
            path=relative(found, root=root),
            dependencies=FrozenList(dependencies(member)),
        )
        for member, found in folders
    )


def workspace(metadata: CargoMetadata) -> FrozenList[Package]:
    folders = FrozenList(folders_of(metadata.packages))
    return FrozenList(members_of(folders, root=metadata.root))


@final
@record
class PrimarySpan:
    file_name: str
    line_start: int | None = None


@final
@record
class SecondarySpan:
    file_name: str
    line_start: int | None = None


type DiagnosticSpan = PrimarySpan | SecondarySpan


@final
@record
class DiagnosticCode:
    code: str


@final
@record
class Diagnostic:
    message: str
    level: str
    code: DiagnosticCode | None = None
    spans: FrozenList[DiagnosticSpan] = FrozenList()
    rendered: str | None = None


@final
@record
class DiagnosticTarget:
    src_path: PurePosixPath


@final
@record(unknown="ignore")
class CargoRecord:
    reason: str


@final
@record(unknown="ignore")
class Artifact:
    manifest_path: PurePosixPath


@final
@record
class CompilerMessage:
    target: DiagnosticTarget
    message: Diagnostic


CARGO_RECORD: Final[Schema[CargoRecord]] = Schema(name="CargoRecord")
ARTIFACT: Final[Schema[Artifact]] = Schema(name="Artifact")
COMPILER_MESSAGE: Final[Schema[CompilerMessage]] = Schema(
    name="CompilerMessage",
)
DETAILED: Final[FrozenOrderedDict[str, Schema[object]]] = FrozenOrderedDict.of({
    "compiler-artifact": ARTIFACT,
    "compiler-message": COMPILER_MESSAGE,
})


def cargo_wanted(text: str, *, records: Records) -> FrozenList[Wanted]:
    reasons = FrozenList(
        Wanted(schema=CARGO_RECORD, text=line)
        for line in text.splitlines()
        if line.lstrip().startswith("{")
    )
    return reasons + FrozenList(
        Wanted(schema=schema, text=wanted.text)
        for wanted in reasons
        if isinstance(
            record := decoded(records, schema=CARGO_RECORD, source=wanted.text),
            Ok,
        )
        and (schema := DETAILED.get(record.value.reason)) is not None
    )


def cargo_records(
    text: str,
    *,
    records: Records,
) -> Result[FrozenList[Artifact | CompilerMessage], Malformed]:
    return collected(
        found
        for line in text.splitlines()
        if line.lstrip().startswith("{")
        for found in detailed(line, records=records)
    )


def detailed(
    line: str,
    *,
    records: Records,
) -> Iterator[Result[Artifact | CompilerMessage, Malformed]]:
    match decoded(records, schema=CARGO_RECORD, source=line):
        case Ok(value=record) if record.reason == "compiler-artifact":
            yield decoded(records, schema=ARTIFACT, source=line)
        case Ok(value=record) if record.reason == "compiler-message":
            yield decoded(records, schema=COMPILER_MESSAGE, source=line)
        case _:
            return


def owner(
    file: PurePosixPath,
    *,
    packages: Iterable[Package],
) -> Package | None:
    def depth(package: Package) -> int:
        return len(package.path.parts)

    owners = FrozenList(
        package
        for package in packages
        if not package.path.parts or package.path in file.parents
    )
    return max(
        owners,
        key=depth,
        default=None,
    )


def owned(file: PurePosixPath, *, packages: Iterable[Package]) -> str:
    package = owner(file, packages=packages)
    return package.name if package else ""


def dependencies(
    names: OrderedSet[str],
    *,
    packages: Iterable[Package],
) -> FrozenOrderedSet[str]:
    return reach(
        names,
        edges=FrozenOrderedDict(
            (package.name, package.dependencies) for package in packages
        ),
    )


def dependents(
    names: OrderedSet[str],
    *,
    packages: OrderedSequence[Package],
) -> FrozenOrderedSet[str]:
    return reach(
        names,
        edges=FrozenOrderedDict(
            (
                package.name,
                FrozenList(
                    other.name
                    for other in packages
                    if package.name in other.dependencies
                ),
            )
            for package in packages
        ),
    )
