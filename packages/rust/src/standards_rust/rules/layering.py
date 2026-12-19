from dataclasses import field
from pathlib import PurePosixPath
from typing import Final, assert_never, final
lazy from collections.abc import Iterable, Iterator

from checks.base.values import Outcome, listing
from std.collections import FrozenList, OrderedSequence
from std.record import record
from std.result import Err, Ok, Result, Steps, do
from std.schema import Malformed

from standards_rust.rules.cargo import (
    CargoPackage,
    InvalidLayer,
    MetadataPayload,
    ShellLayer,
    core_packages,
    metadata_of,
    relative,
    target_kinds,
)

UNLISTED: Final = "the project has no Cargo.toml"
LAYER: Final = "package.metadata.standards.layer"
USE: Final = f'fix: set {LAYER} to "core" or "shell"'
CORELESS: Final = (
    "has binaries but no no_std library to hold the pure core; fix: add a"
    " `#![no_std]` library package for the core, or set"
    f' {LAYER} = "shell" on this package'
)


def issue(root: PurePosixPath, *, package: CargoPackage, problem: str) -> str:
    manifest = relative(package.manifest, root=root)
    return f"{manifest}: {problem}"


def layer_issues(
    root: PurePosixPath,
    *,
    packages: Iterable[CargoPackage],
) -> Iterator[str]:
    return (
        issue(root, package=package, problem=f"{LAYER} is {layer.value}; {USE}")
        for package in packages
        if isinstance(layer := package.layer, InvalidLayer)
    )


def coreless_issues(
    root: PurePosixPath,
    *,
    packages: Iterable[CargoPackage],
) -> Iterator[str]:
    return (
        issue(root, package=package, problem=CORELESS)
        for package in packages
        if "bin" in target_kinds(package)
        and not isinstance(package.layer, ShellLayer)
    )


def judged(
    libraries: OrderedSequence[str],
    *,
    issues: OrderedSequence[str],
) -> Outcome:
    if issues:
        return Outcome(lines=FrozenList(issues), status=1)
    return listing(libraries)


@do
def run(
    document: Result[MetadataPayload, Malformed] | None,
) -> Steps[Outcome, Malformed]:
    metadata = yield from metadata_of(document)
    root = metadata.root
    packages = metadata.packages
    libraries = FrozenList(package.name for package in core_packages(packages))
    coreless = () if libraries else coreless_issues(root, packages=packages)
    issues = layer_issues(root, packages=packages)
    return judged(libraries, issues=FrozenList((*issues, *coreless)))


@final
@record
class Layers:
    libraries: FrozenList[str] = field(default_factory=FrozenList)
    problem: str | None = None


def layered(document: Result[MetadataPayload, Malformed] | None) -> Layers:
    if document is None:
        return Layers(problem=UNLISTED)
    match checked := run(document):
        case Ok(outcome) if outcome.status:
            return Layers(problem="\n".join(outcome.lines) or UNLISTED)
        case Ok(outcome):
            return Layers(libraries=FrozenList(outcome.lines))
        case Err(refused):
            return Layers(problem=f"core-libraries: {refused.message}")
        case _:
            assert_never(checked)
