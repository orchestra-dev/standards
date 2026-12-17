from pathlib import PurePosixPath
from typing import Final, assert_never, final
lazy from collections.abc import Iterable, Iterator

from checks.base.values import absolute, normalized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed

from standards_rust.rules.cargo import (
    CargoDependency,
    MetadataPayload,
    PackageMetadata,
    PackagePayload,
    TargetPayload,
)
from standards_rust.rules.config import (
    BuildScript,
    CargoManifest,
    CargoPackageTable,
    CargoTarget,
    CargoWorkspace,
    Dependencies,
    Dependency,
    FromWorkspace,
    OrdinaryTarget,
    ProcMacroTarget,
    Publish,
    PublishPolicy,
    TargetDiscovery,
    WorkspaceDependency,
)

MANIFEST: Final = "Cargo.toml"
LIBRARY: Final = PurePosixPath("src/lib.rs")
MAIN: Final = PurePosixPath("src/main.rs")
BUILD: Final = PurePosixPath("build.rs")


@final
@record
class Section:
    kind: str
    folder: PurePosixPath
    auto: str


SECTIONS: Final = FrozenList((
    Section(kind="bin", folder=PurePosixPath("src/bin"), auto="autobins"),
    Section(
        kind="example",
        folder=PurePosixPath("examples"),
        auto="autoexamples",
    ),
    Section(kind="test", folder=PurePosixPath("tests"), auto="autotests"),
    Section(kind="bench", folder=PurePosixPath("benches"), auto="autobenches"),
))
LAYOUT: Final = FrozenList((
    *(path.as_posix() for path in (LIBRARY, MAIN, BUILD)),
    *(
        f"{section.folder}/{glob}"
        for section in SECTIONS
        for glob in ("*.rs", "*/main.rs")
    ),
))


@final
@record
class Member:
    folder: str
    manifest: CargoManifest
    files: FrozenOrderedSet[PurePosixPath]


def workspace_of(manifest: CargoManifest) -> CargoWorkspace:
    return manifest.workspace or CargoWorkspace()


def package_of(manifest: CargoManifest) -> CargoPackageTable:
    return manifest.package or CargoPackageTable()


def member_patterns(manifest: CargoManifest) -> FrozenList[str]:
    own = (".",) if manifest.package is not None else ()
    return FrozenList((*own, *workspace_of(manifest).members))


def discovered(
    files: OrderedSet[PurePosixPath],
    *,
    base: PurePosixPath,
) -> Iterator[tuple[str, PurePosixPath]]:
    for path in sorted(files):
        if path == base or not path.is_relative_to(base):
            continue
        name, *rest = path.relative_to(base).parts
        yield (name if rest else name.removesuffix(".rs")), path


def kinds(target: CargoTarget, *, default: str) -> FrozenList[str]:
    match target:
        case ProcMacroTarget():
            return FrozenList(("proc-macro",))
        case OrdinaryTarget(crate_types=kinds):
            return kinds or FrozenList((default,))
        case _:
            assert_never(target)


@final
@record
class Target:
    name: str
    path: PurePosixPath
    kinds: FrozenList[str]


def library(name: str, *, member: Member) -> Iterator[Target]:
    automatic = package_of(member.manifest).automatic.get(
        "autolib", TargetDiscovery.AUTOMATIC
    )
    found = automatic is TargetDiscovery.AUTOMATIC and LIBRARY in member.files
    table = member.manifest.lib or (OrdinaryTarget() if found else None)
    if table is not None:
        yield Target(
            name=table.name
            if table.name is not None
            else name.replace("-", "_"),
            path=table.path or LIBRARY,
            kinds=kinds(table, default="lib"),
        )


def automatic(
    name: str,
    *,
    member: Member,
    section: Section,
) -> FrozenOrderedDict[str, PurePosixPath]:
    package = package_of(member.manifest)
    binary = section.kind == "bin" and MAIN in member.files
    main = ((name, MAIN),) if binary else ()
    found = FrozenOrderedDict((
        *main,
        *discovered(member.files, base=section.folder),
    ))
    return (
        found
        if package.automatic.get(section.auto, TargetDiscovery.AUTOMATIC)
        is TargetDiscovery.AUTOMATIC
        else FrozenOrderedDict()
    )


def declared(
    name: str,
    *,
    member: Member,
    section: Section,
) -> Iterator[Target]:
    found = automatic(name, member=member, section=section)
    named = FrozenOrderedDict(
        (target.name or (target.path.stem if target.path else ""), target)
        for target in member.manifest.targets.get(section.kind, ())
    )
    placed = FrozenList(
        (
            key,
            target,
            target.path or found.get(key) or section.folder / f"{key}.rs",
        )
        for key, target in named.items()
    )
    taken = FrozenOrderedSet(path for _, _, path in placed)
    yield from (
        Target(name=key, path=path, kinds=FrozenList((section.kind,)))
        for key, path in found.items()
        if key not in named and path not in taken
    )
    yield from (
        Target(name=key, path=path, kinds=kinds(target, default=section.kind))
        for key, target, path in placed
    )


def build_script(member: Member) -> Iterator[Target]:
    build = package_of(member.manifest).build
    match (
        BUILD
        if build is BuildScript.DEFAULT
        or (build is None and BUILD in member.files)
        else build
    ):
        case PurePosixPath() as script:
            yield Target(
                name="build-script-build",
                path=script,
                kinds=FrozenList(("custom-build",)),
            )
        case _:
            return


def targets(name: str, *, member: Member) -> Iterator[TargetPayload]:
    found = (
        *library(name, member=member),
        *(
            target
            for section in SECTIONS
            for target in declared(name, member=member, section=section)
        ),
        *build_script(member),
    )
    for target in found:
        yield TargetPayload(
            name=target.name,
            src_path=PurePosixPath(member.folder) / target.path,
            kind=target.kinds,
        )


def located(base: str, *, spec: Dependency) -> Iterator[PurePosixPath]:
    if spec.path is not None:
        yield PurePosixPath(normalized(f"{base}/{spec.path}"))


def dependency_paths(
    root: str,
    *,
    folder: str,
    name: str,
    spec: Dependency,
    shared: Dependencies,
) -> Iterator[PurePosixPath]:
    match spec:
        case WorkspaceDependency():
            workspace_spec = shared.get(name)
            if workspace_spec is not None:
                yield from located(root, spec=workspace_spec)
        case _:
            yield from located(folder, spec=spec)


def dependencies(
    root: str,
    *,
    member: Member,
    shared: Dependencies,
) -> Iterator[CargoDependency]:
    for table in member.manifest.dependencies:
        yield from (
            CargoDependency(path=path)
            for name, spec in table.items()
            for path in dependency_paths(
                root,
                folder=member.folder,
                name=name,
                spec=spec,
                shared=shared,
            )
        )


def published(
    package: CargoPackageTable,
    *,
    workspace: CargoWorkspace,
) -> FrozenList[str] | None:
    value = package.publish
    chosen: Publish = (
        workspace.publish if isinstance(value, FromWorkspace) else value
    )
    if chosen is PublishPolicy.UNRESTRICTED:
        return None
    return FrozenList() if chosen is PublishPolicy.DISABLED else chosen


def standards_of(package: CargoPackageTable) -> PackageMetadata | None:
    standards = package.standards
    return (
        PackageMetadata(standards=standards) if standards is not None else None
    )


def package_payload(
    root: str,
    *,
    member: Member,
    workspace: CargoWorkspace,
) -> Result[PackagePayload, Malformed]:
    package = package_of(member.manifest)
    if package.name is None:
        return Err(
            Malformed(
                message=f"{member.folder}/{MANIFEST} names no package; fix: set package.name",
            ),
        )
    name = package.name
    return Ok(
        PackagePayload(
            name=name,
            manifest_path=PurePosixPath(member.folder) / MANIFEST,
            targets=FrozenList(targets(name, member=member)),
            dependencies=FrozenList(
                dependencies(
                    root,
                    member=member,
                    shared=workspace.dependencies,
                ),
            ),
            metadata=standards_of(package),
            publish=published(package, workspace=workspace),
        ),
    )


@do
def metadata(
    root: str,
    *,
    manifest: CargoManifest,
    members: Iterable[Member],
    target: str | None,
) -> Steps[MetadataPayload, Malformed]:
    workspace = workspace_of(manifest)
    unique = FrozenOrderedDict((member.folder, member) for member in members)
    packages = yield from collected(
        package_payload(root, member=member, workspace=workspace)
        for member in unique.values()
    )
    return MetadataPayload(
        workspace_root=root,
        target_directory=normalized(absolute(target or "target", cwd=root)),
        packages=packages,
    )
