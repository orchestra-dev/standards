from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path, PurePosixPath
lazy from collections.abc import Iterator

from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from checks.base.values import Failed, Reason, Verdict
from checks.runtime.adapters import completed
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from standards_rust.languages.resolved_rules import (
    adjusted,
    current_source_hashes,
    incomplete,
)
from standards_rust.rules.resolved import (
    DERIVED_SERDE_PROTOCOL,
    Diagnostic,
    Report,
    Site,
    Target,
    TargetKind,
)


def test_both_tools_keep_their_failure_and_remedy() -> None:
    syntax = Reason(text="scan failed", fix="repair the scan")
    compiler = Reason(text="compiler missing", fix="install the compiler")
    verdict = incomplete(
        Verdict(status=Failed(reason=syntax)),
        evidence=Verdict(status=Failed(reason=compiler)),
    )
    assert verdict.status == Failed(
        reason=Reason(
            text="compiler missing\nscan failed",
            fix="install the compiler\nrepair the scan",
        )
    )


def source_hash(path: Path) -> str:
    contents = path.read_bytes()
    return sha256(contents).hexdigest()


def scanned_hashes(
    paths: OrderedSequence[PurePosixPath],
    *,
    root: Path,
) -> Iterator[tuple[PurePosixPath, str]]:
    for path in paths:
        local = path.relative_to(root)
        yield path, source_hash(root / local)


def protocol_report(root: Path) -> Report:
    project = PurePosixPath(root)
    library = root / "src/lib.rs"
    hooks = root / "src/hooks.rs"
    source = PurePosixPath(library)
    module = PurePosixPath(hooks)
    library.parent.mkdir()
    _ = library.write_bytes(
        b"""\
mod hooks;
fn encode<T: serde::Serialize, S: serde::Serializer>(
    value: &T, writer: S,
) -> Result<S::Ok, S::Error> { value.serialize(writer) }
""",
    )
    _ = hooks.write_bytes(b"fn helper() {}\n")
    files = FrozenList((source, module))
    hashes = scanned_hashes(files, root=root)
    stamps = FrozenOrderedDict[PurePosixPath, str | None](hashes)
    return Report(
        target=Target(
            manifest=project / "Cargo.toml",
            source=source,
            profile=TargetKind.BUILD,
            features=FrozenList(),
        ),
        package="sample",
        platform="test",
        files=files,
        findings=FrozenList((
            Diagnostic(
                site=Site(
                    path=source,
                    line=2,
                    column=32,
                    byte_column=31,
                    end_line=2,
                    end_column=52,
                    end_byte_column=51,
                ),
                rule=DERIVED_SERDE_PROTOCOL,
                owner="encode",
                message="serialize",
            ),
        )),
        allowed_macros=FrozenList(),
        serde_protocol_sources=stamps,
    )


def protocol_matches() -> FrozenList[Match]:
    protocol = Match(
        path=PurePosixPath("src/lib.rs"),
        line=2,
        column=31,
        rule="type-param",
        message="bound",
        item=UNNAMED,
    )
    payload = replace(protocol, column=10)
    return FrozenList((payload, protocol))


def mismatched_reports(
    report: Report,
    *,
    hashes: OrderedMapping[PurePosixPath, str],
) -> Iterator[Report]:
    source, module = report.files
    changed = FrozenOrderedDict(((module, "0" * 64),))
    stale = report.serde_protocol_sources | changed
    yield replace(report, serde_protocol_sources=stale)
    missing = FrozenOrderedDict[PurePosixPath, str | None]((
        (source, hashes.get(source)),
    ))
    yield replace(report, serde_protocol_sources=missing)


def test_serde_protocol_requires_current_parameter_proof(
    tmp_path: Path,
) -> None:
    project = PurePosixPath(tmp_path)
    setup = protocol_report(tmp_path)
    scanned = scanned_hashes(setup.files, root=tmp_path)
    hashes = FrozenOrderedDict(scanned)
    matches = protocol_matches()

    def checked(*reports: Report) -> FrozenList[Match]:
        return adjusted(
            matches,
            reports=FrozenList(reports),
            project=project,
            codecs=FrozenList(),
            source_hashes=hashes,
        )

    test_target = replace(setup.target, profile=TargetKind.TEST)
    test_report = replace(setup, target=test_target)
    assert checked(setup, test_report) == matches[:1]

    unproven = replace(test_report, findings=FrozenList())
    assert checked(setup, unproven) == matches

    unstamped = replace(test_report, serde_protocol_sources=FrozenOrderedDict())
    assert checked(setup, unstamped) == matches

    for mismatched in mismatched_reports(test_report, hashes=hashes):
        assert checked(setup, mismatched) == matches


def second_profile(project: PurePosixPath, *, report: Report) -> Report:
    module = project / "src/hooks.rs"
    stamp = report.serde_protocol_sources.get(module)
    stamps = FrozenOrderedDict(((module, stamp),))
    target = replace(report.target, source=module)
    return replace(report, target=target, serde_protocol_sources=stamps)


def test_imported_serde_protocol_proof_keeps_the_finding(
    tmp_path: Path,
) -> None:
    project = PurePosixPath(tmp_path)
    setup = protocol_report(tmp_path)
    scanned = scanned_hashes(setup.files, root=tmp_path)
    hashes = FrozenOrderedDict(scanned)
    imported = second_profile(project, report=setup)
    matches = protocol_matches()
    actual = adjusted(
        matches,
        reports=FrozenList((setup, imported)),
        project=project,
        codecs=FrozenList(),
        source_hashes=hashes,
    )
    assert actual == matches


def test_serde_protocol_checks_proofs_outside_declared_files(
    tmp_path: Path,
) -> None:
    project = PurePosixPath(tmp_path)
    setup = protocol_report(tmp_path)
    scanned = scanned_hashes(setup.files, root=tmp_path)
    hashes = FrozenOrderedDict(scanned)
    imported = second_profile(project, report=setup)
    files = FrozenList((imported.target.source,))
    omitted = replace(imported, files=files, findings=FrozenList())
    contradictory = replace(imported, files=files)
    matches = protocol_matches()

    def checked(profile: Report) -> FrozenList[Match]:
        return adjusted(
            matches,
            reports=FrozenList((setup, profile)),
            project=project,
            codecs=FrozenList(),
            source_hashes=hashes,
        )

    assert checked(omitted) == matches[:1]
    assert checked(contradictory) == matches


def recheck_protocol(
    *,
    report: Report,
    project: PurePosixPath,
    hashes: OrderedMapping[PurePosixPath, str],
) -> FrozenList[Match]:
    verify = current_source_hashes(hashes)
    current = completed(verify)
    return adjusted(
        protocol_matches(),
        reports=FrozenList((report,)),
        project=project,
        codecs=FrozenList(),
        source_hashes=current,
    )


def test_serde_protocol_rechecks_module_after_the_scan(tmp_path: Path) -> None:
    directory = tmp_path.resolve()
    project = PurePosixPath(directory)
    setup = protocol_report(directory)
    module = directory / "src/hooks.rs"
    original = module.read_bytes()
    scanned = scanned_hashes(setup.files, root=tmp_path)
    hashes = FrozenOrderedDict(scanned)
    matches = protocol_matches()
    fresh = partial(
        recheck_protocol, report=setup, project=project, hashes=hashes
    )

    assert fresh() == matches[:1]
    _ = module.write_bytes(original + b"\n")
    assert fresh() == matches
    module.unlink()
    assert fresh() == matches
    _ = module.write_bytes(original)
    assert fresh() == matches[:1]


def test_serde_protocol_rejects_replaced_source_symlinks(
    tmp_path: Path,
) -> None:
    directory = tmp_path.resolve()
    project = PurePosixPath(directory)
    setup = protocol_report(directory)
    module = directory / "src/hooks.rs"
    scanned = scanned_hashes(setup.files, root=tmp_path)
    hashes = FrozenOrderedDict(scanned)
    matches = protocol_matches()
    original = module.read_bytes()
    module.unlink()
    relocated = directory / "relocated.rs"
    _ = relocated.write_bytes(original)
    module.symlink_to(relocated)
    assert (
        recheck_protocol(report=setup, project=project, hashes=hashes)
        == matches
    )
