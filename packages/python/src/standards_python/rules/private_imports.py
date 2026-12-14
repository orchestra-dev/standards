import re
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from checks.base.imports import source
from checks.base.values import Finding
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
    grouped,
)
from std.record import record

from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.dependencies import MANIFEST

PRIVATE_IMPORT: Final = "PLC2701"
IMPORTED_NAME: Final = re.compile(
    r"Private name import `(?P<name>\w+)` from external module `(?P<module>[\w.]+)`",
)
TEST_FOLDERS: Final = FrozenOrderedSet(("test", "tests", "__tests__"))


@final
@record
class Package:
    project: PurePosixPath
    directory: PurePosixPath


def project_of(
    path: PurePosixPath,
    *,
    manifests: OrderedSet[PurePosixPath],
) -> PurePosixPath:
    return next(
        (folder for folder in path.parents if folder in manifests),
        PurePosixPath(),
    )


def source_package(
    path: PurePosixPath,
    *,
    project: PurePosixPath,
    files: OrderedSet[PurePosixPath],
) -> Package | None:
    relative = path.relative_to(project)
    match relative.parts:
        case ("src", name, _, *_):
            directory = project / "src" / name
        case (name, _, *_) if project / name / "__init__.py" in files:
            directory = project / name
        case _:
            return None
    return Package(project=project, directory=directory)


def module_name(owned: tuple[str, Package]) -> str:
    name, _ = owned
    return name


def module_packages(
    files: OrderedSet[PurePosixPath],
    *,
    manifests: OrderedSet[PurePosixPath],
) -> FrozenOrderedDict[str, FrozenOrderedSet[Package]]:
    sources = FrozenList(
        (
            str(
                source(
                    path.relative_to(package.directory.parent).as_posix()
                ).module
            ),
            package,
        )
        for path in files
        if PYTHON_CODE.side(path.as_posix()) == "sources"
        if (
            package := source_package(
                path, project=project_of(path, manifests=manifests), files=files
            )
        )
        is not None
    )
    return FrozenOrderedDict(
        (module, FrozenOrderedSet(owner for _, owner in found))
        for module, found in grouped(sources, by=module_name).items()
    )


def test_packages(
    relative: PurePosixPath,
    *,
    local: OrderedSet[Package],
) -> OrderedSet[Package]:
    match relative.parts:
        case (folder, name, _, *_) if folder in TEST_FOLDERS:
            named = FrozenOrderedSet(
                package for package in local if package.directory.name == name
            )
            return named or local
        case (folder, _, *_) if folder in TEST_FOLDERS:
            return local
        case _:
            return (
                local
                if relative.parent == PurePosixPath()
                else FrozenOrderedSet()
            )


def test_owns(
    path: PurePosixPath,
    *,
    owner: Package,
    packages: OrderedSet[Package],
    manifests: OrderedSet[PurePosixPath],
) -> bool:
    if (
        PYTHON_CODE.side(path.as_posix()) != "tests"
        or project_of(path, manifests=manifests) != owner.project
    ):
        return False
    local = FrozenOrderedSet(
        package for package in packages if package.project == owner.project
    )
    return path.is_relative_to(owner.directory) or test_packages(
        path.relative_to(owner.project), local=local
    ) == FrozenOrderedSet((owner,))


def allowed_import(
    finding: Finding,
    *,
    modules: Mapping[str, FrozenOrderedSet[Package]],
    packages: OrderedSet[Package],
    manifests: OrderedSet[PurePosixPath],
) -> bool:
    if finding.rule != PRIVATE_IMPORT or finding.path is None:
        return False
    named = IMPORTED_NAME.fullmatch(finding.message)
    if named is None:
        return False
    target = f"{named.group('module')}.{named.group('name')}"
    owners = modules.get(target)
    if owners is None or len(owners) != 1:
        return False
    return test_owns(
        finding.path,
        owner=next(iter(owners)),
        packages=packages,
        manifests=manifests,
    )


def private_imports(
    found: Sequence[Finding],
    *,
    paths: Sequence[str],
) -> FrozenList[Finding]:
    if not any(item.rule == PRIVATE_IMPORT for item in found):
        return FrozenList(found)
    files = FrozenOrderedSet(map(PurePosixPath, paths))
    manifests = FrozenOrderedSet(
        path.parent for path in files if path.name == MANIFEST
    )
    modules = module_packages(files, manifests=manifests)
    packages = FrozenOrderedSet(
        package for owners in modules.values() for package in owners
    )
    return FrozenList(
        finding
        for finding in found
        if not allowed_import(
            finding, modules=modules, packages=packages, manifests=manifests
        )
    )
