from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.stale import STALE
from checks.base.values import DRIVE, Finding, Passed, Verdict
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import field, stateful
from std.result import Ok, Result, Steps, do
from std.schema import Malformed
lazy from checks.base.markup import XmlElement
lazy from checks.base.schema import Records

from standards_rust.rules.cargo import (
    Artifact,
    CargoMetadata,
    CompilerMessage,
    Package,
    cargo_records,
    dependents,
    owner,
    relative,
    workspace,
)

TESTS: Final = FrozenOrderedSet("test")
ANALYSES: Final = FrozenOrderedSet("core", "api")
REACHED_ONLY_WHERE_BUILT: Final = FrozenOrderedSet("lint", "core")
FOUND_WHERE_OWNED: Final = FrozenOrderedSet("mutation")
TEST_FAILURES: Final = FrozenOrderedSet("failure", "error")
ERROR: Final = "error"


@final
@stateful
class Evidence:
    built: str = ""
    records: Records = field(default_factory=FrozenOrderedDict)
    findings: FrozenList[Finding] | None = None
    tests: XmlElement | None = None
    undocumented: FrozenList[str] = FrozenList()


def owners(
    paths: Iterable[PurePosixPath],
    *,
    root: PurePosixPath,
    packages: OrderedSequence[Package],
) -> OrderedMapping[PurePosixPath, str] | None:
    inside = FrozenOrderedDict.of_pairs(
        (path, relative(path, root=root)) for path in paths
    )
    found = FrozenOrderedDict.of_pairs(
        (path, owner(place, packages=packages))
        for path, place in inside.items()
        if not outside(place)
    )
    if len(found) != len(inside) or None in found.values():
        return None
    return FrozenOrderedDict.of_pairs(
        (path, package.name) for path, package in found.items() if package
    )


def outside(path: PurePosixPath) -> bool:
    parent = PurePosixPath("..") in path.parents
    return (
        path.is_absolute() or parent or DRIVE.match(path.as_posix()) is not None
    )


def built_packages(
    records: Iterable[Artifact | CompilerMessage],
    *,
    packages: Iterable[Package],
    root: PurePosixPath,
) -> OrderedSet[str]:
    manifests = FrozenOrderedDict.of_pairs(
        (package.path / "Cargo.toml", package.name) for package in packages
    )
    return FrozenOrderedSet.of(
        name
        for artifact in records
        if isinstance(artifact, Artifact)
        if (name := manifests.get(relative(artifact.manifest_path, root=root)))
        is not None
    )


def failed_targets(
    records: Iterable[Artifact | CompilerMessage],
) -> Iterator[PurePosixPath]:
    return (
        record.target.src_path
        for record in records
        if isinstance(record, CompilerMessage) and record.message.level == ERROR
    )


def found_paths(
    findings: OrderedSequence[Finding],
) -> Iterator[PurePosixPath] | None:
    if any(
        finding.rule == STALE or finding.path is None for finding in findings
    ):
        return None
    return (finding.path for finding in findings if finding.path is not None)


def binary_package(binary: str) -> str:
    package, _, _ = binary.partition("::")
    return package


def failed_case(case: XmlElement) -> bool:
    failures = (child.tag in TEST_FAILURES for child in case.children)
    return case.tag == "testcase" and any(failures)


def tests_failed(
    report: XmlElement | None,
    *,
    packages: Iterable[Package],
) -> FrozenOrderedSet[str] | None:
    if report is None:
        return None
    members = FrozenOrderedSet.of(package.name for package in packages)
    binaries = FrozenOrderedSet.of(
        binary_package(suite.attribute("name"))
        for suite in report.children
        if suite.tag == "testsuite"
        for case in suite.children
        if failed_case(case)
    )
    return None if any(name not in members for name in binaries) else binaries


def unbuilt(
    records: Iterable[Artifact | CompilerMessage],
    *,
    packages: OrderedSequence[Package],
    root: PurePosixPath,
) -> OrderedSet[str]:
    built = built_packages(records, packages=packages, root=root)
    return FrozenOrderedSet.of(
        package.name for package in packages if package.name not in built
    )


@do
def analysed(
    check: str,
    *,
    evidence: Evidence,
    packages: OrderedSequence[Package],
    root: PurePosixPath,
) -> Steps[FrozenOrderedSet[str] | None, Malformed]:
    records = yield from cargo_records(evidence.built, records=evidence.records)
    findings = evidence.findings if check in ANALYSES else FrozenList()
    paths = found_paths(findings) if findings is not None else None
    match (
        owning(failed_targets(records), root=root, packages=packages),
        owning(paths, root=root, packages=packages)
        if paths is not None
        else None,
    ):
        case FrozenOrderedSet() as built, FrozenOrderedSet() as found:
            broken = FrozenOrderedSet.of(evidence.undocumented) | built
            failing = dependents(broken, packages=packages) | found
        case _:
            return None
    if check not in REACHED_ONLY_WHERE_BUILT:
        return failing
    return failing | unbuilt(records, packages=packages, root=root)


def owning(
    paths: Iterable[PurePosixPath],
    *,
    root: PurePosixPath,
    packages: OrderedSequence[Package],
) -> FrozenOrderedSet[str] | None:
    named = owners(paths, root=root, packages=packages)
    return FrozenOrderedSet.of(named.values()) if named is not None else None


def found_in(
    findings: OrderedSequence[Finding],
    *,
    packages: OrderedSequence[Package],
    root: PurePosixPath,
) -> FrozenOrderedSet[str] | None:
    paths = found_paths(findings)
    return (
        owning(paths, root=root, packages=packages)
        if paths is not None
        else None
    )


def failed_or_unreached(
    check: str,
    *,
    evidence: Evidence,
    metadata: CargoMetadata,
) -> Result[FrozenOrderedSet[str] | None, Malformed]:
    return failed_among(
        check,
        evidence=evidence,
        packages=workspace(metadata),
        root=metadata.root,
    )


def failed_among(
    check: str,
    *,
    evidence: Evidence,
    packages: OrderedSequence[Package],
    root: PurePosixPath,
) -> Result[FrozenOrderedSet[str] | None, Malformed]:
    if check in TESTS:
        return Ok(tests_failed(evidence.tests, packages=packages))
    found = evidence.findings
    if check in FOUND_WHERE_OWNED:
        return Ok(
            found_in(found, packages=packages, root=root)
            if found is not None
            else None,
        )
    return (
        analysed(
            check,
            evidence=evidence,
            packages=packages,
            root=root,
        )
        if check in ANALYSES | REACHED_ONLY_WHERE_BUILT
        else Ok(None)
    )


def unfinished(statuses: OrderedMapping[str, int]) -> Iterator[str]:
    return (name for name, status in statuses.items() if status)


def analysis_findings(
    checked: Verdict | None,
) -> FrozenList[Finding] | None:
    if checked is None:
        return None
    finished = isinstance(checked.status, Passed) or bool(checked.findings)
    return checked.findings if finished else None


@do
def passed(
    check: str,
    *,
    status: str,
    evidence: Evidence,
    selected: OrderedSequence[str],
    metadata: CargoMetadata,
) -> Steps[FrozenOrderedSet[str], Malformed]:
    if status == "0":
        return FrozenOrderedSet.of(selected)
    failed = yield from failed_or_unreached(
        check, evidence=evidence, metadata=metadata
    )
    if failed is None or not any(name in failed for name in selected):
        return FrozenOrderedSet()
    return FrozenOrderedSet.of(name for name in selected if name not in failed)
