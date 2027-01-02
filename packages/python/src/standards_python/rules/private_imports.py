import re
from ast import Import, ImportFrom
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterator

from checks.base.imports import imported, parsed_module, source
from checks.base.modules import ModuleName
from checks.base.values import Finding
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import grouped
from std.record import record
from std.result import Ok

from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.dependencies import MANIFEST

PRIVATE_IMPORT: Final = "PLC2701"
IMPORTED_NAME: Final = re.compile(
    r"Private name import `(?P<name>\w+)` from external module `(?P<module>[\w.]+)`",
)
TEST_FOLDERS: Final = FrozenOrderedSet("test", "tests", "__tests__")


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
) -> OrderedMapping[str, FrozenOrderedSet[Package]]:
    def owned_name(path: PurePosixPath, *, package: Package) -> str:
        relative = path.relative_to(package.directory.parent)
        return str(source(relative).module)

    sources = FrozenList.of(
        (owned_name(path, package=package), package)
        for path in files
        if PYTHON_CODE.side(path) == "sources"
        if (
            package := source_package(
                path, project=project_of(path, manifests=manifests), files=files
            )
        )
        is not None
    )
    return FrozenOrderedDict.of_pairs(
        (module, FrozenOrderedSet.of(owner for _, owner in found))
        for module, found in (sources ^ grouped(by=module_name)).items()
    )


def test_packages(
    relative: PurePosixPath,
    *,
    local: OrderedSet[Package],
) -> OrderedSet[Package]:
    match relative.parts:
        case (folder, name, _, *_) if folder in TEST_FOLDERS:
            named = FrozenOrderedSet.of(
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
        PYTHON_CODE.side(path) != "tests"
        or project_of(path, manifests=manifests) != owner.project
    ):
        return False
    local = FrozenOrderedSet.of(
        package for package in packages if package.project == owner.project
    )
    return path.is_relative_to(owner.directory) or test_packages(
        path.relative_to(owner.project), local=local
    ) == FrozenOrderedSet(owner)


def ruff_target(finding: Finding) -> str | None:
    if finding.rule != PRIVATE_IMPORT:
        return None
    named = IMPORTED_NAME.fullmatch(finding.message)
    return f"{named.group('module')}.{named.group('name')}" if named else None


def allowed_import(
    finding: Finding,
    *,
    modules: OrderedMapping[str, FrozenOrderedSet[Package]],
    packages: OrderedSet[Package],
    manifests: OrderedSet[PurePosixPath],
) -> bool:
    if finding.path is None:
        return False
    owners = modules.get(ruff_target(finding) or "")
    if owners is None or len(owners) != 1:
        return False
    owner = next(iter(owners))
    return test_owns(
        finding.path,
        owner=owner,
        packages=packages,
        manifests=manifests,
    )


def private_prefixes(module: ModuleName) -> Iterator[str]:
    for length, name in enumerate(module.parts, start=1):
        if name.startswith("_") and not name.startswith("__"):
            yield ".".join(module.parts[:length])


def import_targets(
    path: PurePosixPath,
    *,
    text: str,
) -> Iterator[tuple[int, str]]:
    match parsed_module(text):
        case Ok(tree):
            pass
        case _:
            return
    for entry in imported(tree, origin=source(path)):
        node = entry.statement
        match node:
            case ImportFrom(level=level) if not level:
                continue
            case Import() | ImportFrom():
                for target in (entry.module, *entry.members):
                    yield from (
                        (node.lineno, name) for name in private_prefixes(target)
                    )
            case _:
                pass


def crossed(
    path: PurePosixPath,
    *,
    owners: OrderedSet[Package] | None,
    packages: OrderedSet[Package],
    manifests: OrderedSet[PurePosixPath],
) -> bool:
    if owners is None or len(owners) != 1:
        return False
    owner = next(iter(owners))
    return not (
        path.is_relative_to(owner.directory)
        or test_owns(path, owner=owner, packages=packages, manifests=manifests)
    )


def missed_imports(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    found: OrderedSequence[Finding],
    modules: OrderedMapping[str, FrozenOrderedSet[Package]],
    packages: OrderedSet[Package],
    manifests: OrderedSet[PurePosixPath],
) -> Iterator[Finding]:
    reported = FrozenOrderedSet.of(
        (item.path, item.line, ruff_target(item)) for item in found
    )

    def within_project(path: PurePosixPath) -> PurePosixPath:
        return path.relative_to(project_of(path, manifests=manifests))

    seen = FrozenOrderedSet.of(
        (path, line, target)
        for path, text in sources.items()
        for line, target in import_targets(within_project(path), text=text)
        if (path, line, target) not in reported
        if crossed(
            path,
            owners=modules.get(target),
            packages=packages,
            manifests=manifests,
        )
    )
    yield from (
        Finding(
            rule=PRIVATE_IMPORT,
            path=path,
            line=line,
            message=f"Private module `{target}` belongs to another package",
        )
        for path, line, target in seen
    )


def private_imports(
    found: OrderedSequence[Finding],
    *,
    paths: OrderedSequence[PurePosixPath],
    sources: OrderedMapping[PurePosixPath, str] | None = None,
) -> FrozenList[Finding]:
    if not sources and not any(item.rule == PRIVATE_IMPORT for item in found):
        return FrozenList.of(found)
    files = FrozenOrderedSet.of(paths)
    manifests = FrozenOrderedSet.of(
        path.parent for path in files if path.name == MANIFEST
    )
    modules = module_packages(files, manifests=manifests)
    packages = FrozenOrderedSet.of(
        package for owners in modules.values() for package in owners
    )
    return FrozenList(
        *(
            finding
            for finding in found
            if not allowed_import(
                finding, modules=modules, packages=packages, manifests=manifests
            )
        ),
        *missed_imports(
            sources or FrozenOrderedDict(),
            found=found,
            modules=modules,
            packages=packages,
            manifests=manifests,
        ),
    )
