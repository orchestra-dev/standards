from dataclasses import field
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.stale import STALE
from checks.base.values import DRIVE, Finding, Passed, Verdict, normalized
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.collections import ReadableMapping, ReadableSequence
lazy from checks.base.markup import XmlElement
lazy from checks.base.schema import Records
lazy from std.collections import OrderedMapping, OrderedSet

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

TESTS: Final = FrozenOrderedSet(("test",))
ANALYSES: Final = FrozenOrderedSet(("core", "api"))
REACHED_ONLY_WHERE_BUILT: Final = FrozenOrderedSet(("lint", "core"))
FOUND_WHERE_OWNED: Final = FrozenOrderedSet(("mutation",))
TEST_FAILURES: Final = FrozenOrderedSet(("failure", "error"))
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
    paths: Iterable[str],
    *,
    root: str,
    packages: ReadableSequence[Package],
) -> OrderedMapping[str, str] | None:
    inside = FrozenOrderedDict(
        (path, relative(path, root=root)) for path in paths
    )
    found = FrozenOrderedDict(
        (path, owner(place, packages=packages))
        for path, place in inside.items()
        if not outside(place)
    )
    if len(found) != len(inside) or None in found.values():
        return None
    return FrozenOrderedDict(
        (path, package.name) for path, package in found.items() if package
    )


def outside(path: str) -> bool:
    return (
        PurePosixPath(path).is_absolute()
        or path.startswith("../")
        or DRIVE.match(path) is not None
    )


def built_packages(
    records: Iterable[Artifact | CompilerMessage],
    *,
    packages: Iterable[Package],
    root: str,
) -> OrderedSet[str]:
    manifests = FrozenOrderedDict(
        ((package.path / "Cargo.toml").as_posix(), package.name)
        for package in packages
    )
    return FrozenOrderedSet(
        name
        for artifact in records
        if isinstance(artifact, Artifact)
        if (name := manifests.get(relative(artifact.manifest_path, root=root)))
        is not None
    )


def failed_targets(
    records: Iterable[Artifact | CompilerMessage],
) -> Iterator[str]:
    return (
        str(record.target.src_path)
        for record in records
        if isinstance(record, CompilerMessage) and record.message.level == ERROR
    )


def found_paths(findings: ReadableSequence[Finding]) -> Iterator[str] | None:
    if any(
        finding.rule == STALE or finding.path is None for finding in findings
    ):
        return None
    return (finding.path.as_posix() for finding in findings if finding.path)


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
    members = FrozenOrderedSet(package.name for package in packages)
    binaries = FrozenOrderedSet(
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
    packages: ReadableSequence[Package],
    root: str,
) -> OrderedSet[str]:
    built = built_packages(records, packages=packages, root=root)
    return FrozenOrderedSet(
        package.name for package in packages if package.name not in built
    )


def analysed(
    check: str,
    *,
    evidence: Evidence,
    packages: ReadableSequence[Package],
    root: str,
) -> Result[FrozenOrderedSet[str] | None, Malformed]:
    records = cargo_records(evidence.built, records=evidence.records)
    if isinstance(records, Err):
        return Err(records.error)
    findings = evidence.findings if check in ANALYSES else ()
    paths = found_paths(findings) if findings is not None else None
    match (
        owning(failed_targets(records.value), root=root, packages=packages),
        owning(paths, root=root, packages=packages)
        if paths is not None
        else None,
    ):
        case FrozenOrderedSet() as built, FrozenOrderedSet() as found:
            broken = FrozenOrderedSet(evidence.undocumented) | built
            failing = dependents(broken, packages=packages) | found
        case _:
            return Ok(None)
    if check not in REACHED_ONLY_WHERE_BUILT:
        return Ok(failing)
    return Ok(failing | unbuilt(records.value, packages=packages, root=root))


def owning(
    paths: Iterable[str],
    *,
    root: str,
    packages: ReadableSequence[Package],
) -> FrozenOrderedSet[str] | None:
    named = owners(paths, root=root, packages=packages)
    return FrozenOrderedSet(named.values()) if named is not None else None


def found_in(
    findings: ReadableSequence[Finding],
    *,
    packages: ReadableSequence[Package],
    root: str,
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
    packages: ReadableSequence[Package],
    root: str,
) -> Result[FrozenOrderedSet[str] | None, Malformed]:
    if check in TESTS:
        return Ok(tests_failed(evidence.tests, packages=packages))
    found = evidence.findings
    if check in FOUND_WHERE_OWNED:
        return Ok(
            found_in(found, packages=packages, root=normalized(root))
            if found is not None
            else None,
        )
    return (
        analysed(
            check,
            evidence=evidence,
            packages=packages,
            root=normalized(root),
        )
        if check in ANALYSES | REACHED_ONLY_WHERE_BUILT
        else Ok(None)
    )


def unfinished(statuses: ReadableMapping[str, int]) -> Iterator[str]:
    return (name for name, status in statuses.items() if status)


def analysis_findings(
    checked: Verdict | None,
) -> FrozenList[Finding] | None:
    if checked is None:
        return None
    finished = isinstance(checked.status, Passed) or bool(checked.findings)
    return checked.findings if finished else None


def passed(
    check: str,
    *,
    status: str,
    evidence: Evidence,
    selected: ReadableSequence[str],
    metadata: CargoMetadata,
) -> Result[FrozenList[str], Malformed]:
    if status == "0":
        return Ok(FrozenList(selected))
    failing = failed_or_unreached(check, evidence=evidence, metadata=metadata)
    if isinstance(failing, Err):
        return Err(failing.error)
    failed = failing.value
    if failed is None or not any(name in failed for name in selected):
        return Ok(FrozenList())
    return Ok(FrozenList(name for name in selected if name not in failed))
