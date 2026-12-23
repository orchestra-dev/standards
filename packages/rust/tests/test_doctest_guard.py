from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final, Literal

import pytest
from checks.base.ast_grep import ByteRange, Match
from checks.base.items import UNNAMED
from checks.runtime.adapters import completed
from checks.runtime.keying import tracked_snapshot
from standards_testkit.worktrees import tracked_project
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)

from standards_rust.languages.doctest_guard import (
    GUARD,
    CargoArtifact,
    CargoPackageId,
    CargoProfile,
    CargoTarget,
    PackageFields,
    WorkspaceAnalysis,
    WorkspaceFields,
    WorkspaceTarget,
    kept_findings,
    verified_guards,
)
from standards_rust.rules.resolved import (
    ArtifactKind,
    Report,
    Target,
    TargetKind,
)

MANIFEST: Final = (
    '[package]\nname = "proof"\nversion = "0.1.0"\n[lib]\ndoctest = false\n'
)
ROOT: Final = PurePosixPath("src/lib.rs")
SOURCE: Final = GUARD + "\npub fn working() {}\n"
CANDIDATES: Final = FrozenOrderedSet((ROOT,))


def scan() -> Match:
    return Match(
        path=ROOT,
        line=1,
        column=0,
        rule="cfg-predicate",
        message="guard",
        item=UNNAMED,
        byte_range=ByteRange(start=0, end=len(GUARD)),
        text=GUARD,
    )


def package_at(
    project: Path,
    *,
    targets: OrderedSequence[WorkspaceTarget],
) -> PackageFields:
    return PackageFields(
        id=CargoPackageId("fixture"),
        name="proof",
        manifest_path=project / "Cargo.toml",
        source=None,
        dependencies=FrozenList(),
        features=FrozenOrderedDict(),
        targets=FrozenList(targets),
    )


def observed(project: Path) -> Report:
    return Report(
        target=Target(
            source=PurePosixPath((project / ROOT).as_posix()),
            manifest=PurePosixPath((project / "Cargo.toml").as_posix()),
            profile=TargetKind.BUILD,
            features=FrozenList(),
        ),
        package="proof",
        platform="host",
        files=FrozenList((PurePosixPath((project / ROOT).as_posix()),)),
        findings=FrozenList(),
        allowed_macros=FrozenList(),
        artifact=ArtifactKind.LIBRARY,
    )


def workspace(project: Path, *, package: PackageFields) -> WorkspaceFields:
    return WorkspaceFields(
        packages=FrozenList((package,)),
        workspace_members=FrozenList((package.get("id"),)),
        workspace_root=project,
    )


def fixture(
    project: Path,
    *,
    manifest: str = MANIFEST,
    source: str = SOURCE,
) -> Path:
    return tracked_project(
        project,
        files=FrozenOrderedDict.of({
            "Cargo.toml": manifest,
            ROOT.as_posix(): source,
            "src/module.rs": SOURCE,
            "src/main.rs": "fn main() {}\n",
        }),
    )


def disabled_target(path: Path, *, kind: str = "lib") -> WorkspaceTarget:
    return WorkspaceTarget(
        src_path=path, kind=FrozenList((kind,)), doctest=False
    )


def active(
    project: Path,
    *,
    root: PurePosixPath = ROOT,
    kind: str = "lib",
    package: str = "fixture",
    setting: Literal["enabled", "disabled"] = "disabled",
) -> CargoArtifact:
    return CargoArtifact(
        reason="compiler-artifact",
        package_id=CargoPackageId(package),
        manifest_path=project / "Cargo.toml",
        target=CargoTarget(
            src_path=project / root,
            kind=FrozenList((kind,)),
            doctest=setting == "enabled",
        ),
        profile=CargoProfile(test=False),
        fresh=False,
        features=FrozenList(),
    )


def analysis_at(
    project: Path,
    *,
    target: WorkspaceTarget,
    other_targets: OrderedSequence[WorkspaceTarget] | None = None,
    other_reports: OrderedSequence[Report] | None = None,
    other_artifacts: OrderedSequence[CargoArtifact] | None = None,
) -> WorkspaceAnalysis:
    package = package_at(
        project, targets=FrozenList((target, *(other_targets or ())))
    )
    return WorkspaceAnalysis(
        workspace=workspace(project, package=package),
        reports=FrozenList((observed(project), *(other_reports or ()))),
        artifacts=FrozenList((active(project), *(other_artifacts or ()))),
    )


def proved(
    project: Path,
    *,
    analysis: WorkspaceAnalysis,
) -> OrderedSet[PurePosixPath]:
    snapshot = tracked_snapshot(project)
    return completed(
        verified_guards(
            analysis=analysis,
            project=project,
            snapshot=snapshot,
            paths=CANDIDATES,
        )
    )


@pytest.mark.parametrize(
    ("source", "manifest", "admitted"),
    FrozenList((
        (SOURCE, MANIFEST, "accept"),
        (SOURCE.replace("\n", "\r\n"), MANIFEST, "accept"),
        (SOURCE, MANIFEST.replace("false", "true"), "keep"),
        (SOURCE, MANIFEST.replace("false", '"false"'), "keep"),
        (SOURCE, MANIFEST.replace("doctest = false\n", ""), "keep"),
        (SOURCE, MANIFEST.replace("[lib]", "[package.metadata]"), "keep"),
        (SOURCE, MANIFEST + 'path = "src/module.rs"\n', "keep"),
        (SOURCE, MANIFEST + 'path = "./src/lib.rs"\n', "accept"),
        (SOURCE, MANIFEST + "doctest = false\n", "keep"),
        (SOURCE.replace("not(doctest)", "doctest"), MANIFEST, "keep"),
        (
            SOURCE.replace("not(doctest)", "all(not(doctest), unix)"),
            MANIFEST,
            "keep",
        ),
        (SOURCE.replace("cfg(", "cfg ("), MANIFEST, "keep"),
        ("// before\n" + SOURCE, MANIFEST, "keep"),
        ("\ufeff" + SOURCE, MANIFEST, "keep"),
        (SOURCE.replace("\n", " \n", 1), MANIFEST, "keep"),
        ('const TEXT: &str = r#"\n' + SOURCE + '"#;', MANIFEST, "keep"),
    )),
)
def test_manifest_and_first_line(
    tmp_path: Path,
    source: str,
    manifest: str,
    admitted: Literal["accept", "keep"],
) -> None:
    project = fixture(tmp_path / "project", manifest=manifest, source=source)
    analysis = analysis_at(project, target=disabled_target(project / ROOT))
    assert bool(proved(project, analysis=analysis)) is (admitted == "accept")


def test_only_the_proven_scanner_row_is_filtered(tmp_path: Path) -> None:
    project = fixture(tmp_path / "project")
    analysis = analysis_at(project, target=disabled_target(project / ROOT))
    admitted = proved(project, analysis=analysis)
    assert admitted == CANDIDATES
    first = scan()
    retained = (
        replace(first, line=2),
        replace(first, column=1),
        replace(first, rule="cfg-host"),
        replace(first, path=PurePosixPath("src/module.rs")),
    )
    assert kept_findings(
        FrozenList((first, *retained)),
        admitted=admitted,
    ) == FrozenList(retained)
    conflicting = (
        first,
        replace(first, byte_range=None),
        replace(first, text=None),
        replace(first, text="#![cfg(doctest)]"),
        replace(first, byte_range=ByteRange(start=1, end=len(GUARD) + 1)),
    )
    assert kept_findings(
        FrozenList((first, *conflicting)),
        admitted=admitted,
    ) == FrozenList((first, *conflicting))


@pytest.mark.parametrize(
    ("kind", "setting"),
    FrozenList((
        ("bin", "disabled"),
        ("example", "disabled"),
        ("proc-macro", "disabled"),
        ("lib", "enabled"),
        ("lib", "missing"),
    )),
)
def test_manifest_cannot_replace_cargo_proof(
    tmp_path: Path,
    kind: str,
    setting: Literal["disabled", "enabled", "missing"],
) -> None:
    project = fixture(tmp_path / "project")
    path = project / ROOT
    kinds = FrozenList((kind,))
    target = (
        WorkspaceTarget(src_path=path, kind=kinds)
        if setting == "missing"
        else WorkspaceTarget(
            src_path=path, kind=kinds, doctest=setting == "enabled"
        )
    )
    analysis = analysis_at(project, target=target)
    assert not proved(project, analysis=analysis)


@pytest.mark.parametrize("origin", FrozenList(("direct", "symlink")))
def test_duplicate_canonical_target_root(
    tmp_path: Path,
    origin: Literal["direct", "symlink"],
) -> None:
    project = fixture(tmp_path / "project")
    source = project / ROOT
    shadow = project / "src/alias.rs"
    shadow.symlink_to(source)
    analysis = analysis_at(
        project,
        target=disabled_target(source),
        other_targets=FrozenList((
            disabled_target(
                shadow if origin == "symlink" else source, kind="bin"
            ),
        )),
    )
    assert not proved(project, analysis=analysis)


@pytest.mark.parametrize(
    "changed", FrozenList(("source", "manifest", "symlink"))
)
def test_stale_worktree(tmp_path: Path, changed: str) -> None:
    project = fixture(tmp_path / "project")
    analysis = analysis_at(project, target=disabled_target(project / ROOT))
    snapshot = tracked_snapshot(project)
    match changed:
        case "source":
            _ = (project / ROOT).write_text(SOURCE + "pub struct Changed;\n")
        case "manifest":
            _ = (project / "Cargo.toml").write_text(
                MANIFEST.replace("false", "true")
            )
        case _:
            (project / ROOT).unlink()
            (project / ROOT).symlink_to(project / "src/module.rs")
    assert not completed(
        verified_guards(
            analysis=analysis,
            project=project,
            snapshot=snapshot,
            paths=CANDIDATES,
        )
    )


@pytest.mark.parametrize(
    "conflict", FrozenList(("package", "manifest", "artifact", "test_harness"))
)
def test_all_compiler_roots_agree(tmp_path: Path, conflict: str) -> None:
    project = fixture(tmp_path / "project")
    report = observed(project)
    match conflict:
        case "package":
            second = replace(report, package="elsewhere")
        case "manifest":
            second = replace(
                report,
                target=replace(
                    report.target,
                    manifest=report.target.manifest.parent / "Elsewhere.toml",
                ),
            )
        case "artifact":
            second = replace(report, artifact=ArtifactKind.OTHER)
        case _:
            second = replace(
                report,
                target=replace(report.target, profile=TargetKind.TEST),
                artifact=ArtifactKind.OTHER,
            )
    analysis = analysis_at(
        project,
        target=disabled_target(project / ROOT),
        other_reports=FrozenList((second,)),
    )
    assert bool(proved(project, analysis=analysis)) is (
        conflict == "test_harness"
    )
    incomplete = replace(analysis, reports=FrozenList((second,)))
    assert not proved(project, analysis=incomplete)


def test_active_cargo_target_must_agree(tmp_path: Path) -> None:
    project = fixture(tmp_path / "project")
    base = analysis_at(project, target=disabled_target(project / ROOT))
    empty = replace(base, artifacts=FrozenList())
    assert not proved(project, analysis=empty)
    alias = PurePosixPath("src/alias.rs")
    (project / alias).symlink_to(project / ROOT)
    for row in (
        active(project, kind="bin"),
        active(project, package="outside-workspace"),
        active(project, setting="enabled"),
        active(project, root=alias, kind="example"),
    ):
        conflicted = replace(base, artifacts=FrozenList((*base.artifacts, row)))
        assert not proved(project, analysis=conflicted)
