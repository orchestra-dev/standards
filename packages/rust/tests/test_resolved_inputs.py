from dataclasses import replace
from pathlib import Path

import pytest
from checks.plan.declaration import Finished, Invocation, Tools
from checks.runtime.process import SUBPROCESSES
from librarian.shell.interfaces.digests import DirectoryReads
from standards_testkit.fakes import installed
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import FrozenList
from std.effect import Effect, settled
from std.result import Err, Ok, raised, value

from standards_rust.languages.resolved_inputs import (
    digest,
    external_files,
    package_files,
)
from tests.crates import MANIFEST, crate


def test_an_external_dependency_cannot_redirect_the_package_root(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    provider = tmp_path / "provider"
    crate(provider, source="pub fn count() -> u8 { 5 }")
    linked = tmp_path / "linked"
    linked.symlink_to(provider, target_is_directory=True)
    assert isinstance(external_files(linked, root=root) > runtime.run, Err)
    assert isinstance(package_files(linked) > runtime.run, Err)


def test_external_package_members_are_observed_on_each_walk(
    tmp_path: Path,
) -> None:
    provider = tmp_path / "provider"
    crate(provider, source="pub fn count() -> u8 { 5 }")
    marker = tmp_path / "command"
    marker.mkdir()
    walk = package_files(provider, reads=DirectoryReads(marker))
    before = raised(walk > runtime.run)
    nested = provider / "src" / "added"
    nested.mkdir()
    extra = nested / "value.rs"
    later = provider / "src.rs"
    extra.touch()
    later.touch()
    added = raised(walk > runtime.run)
    assert added == FrozenList((
        provider / "Cargo.toml",
        extra,
        provider / "src" / "lib.rs",
        later,
    ))
    extra.unlink()
    later.unlink()
    assert raised(walk > runtime.run) == before
    extra.symlink_to(provider / "src" / "lib.rs")
    assert isinstance(walk > runtime.run, Err)


def test_the_evidence_key_changes_if_a_path_dependency_changes(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    provider = tmp_path / "provider"
    crate(project, source="pub fn pass() -> u8 { dependency::value() }")
    _ = (project / "Cargo.toml").write_text(
        MANIFEST + '\n[dependencies]\ndependency = { path = "../provider" }\n'
    )
    crate(provider, source="pub fn value() -> u8 { 1 }")
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "dependency")
    )
    marker = tmp_path / "command"
    marker.mkdir()
    given = replace(
        real(project, tools=SUBPROCESSES), directories=DirectoryReads(marker)
    )
    derived = value(digest(given) > runtime.run)
    assert derived is not None
    assert value(digest(given) > runtime.run) == derived
    _ = (provider / "src/lib.rs").write_text("pub fn value() -> u8 { 2 }")
    changed = value(digest(given) > runtime.run)
    assert changed is not None
    assert changed != derived
    assert not (project / "Cargo.lock").exists()


@pytest.mark.parametrize(
    ("flag", "unavailable"),
    FrozenList((
        ("--no-deps", Finished(status=1)),
        (
            "--no-deps",
            Finished(
                status=0,
                stdout=b'{"packages":[],"workspace_root":"/","workspace_members":[]}',
            ),
        ),
        ("--no-deps", Finished(status=0, stdout=b"\xff")),
        ("--all-features", Finished(status=0, stdout=b"{}")),
        ("--all-features", Finished(status=1)),
        ("-vV", Finished(status=1)),
        ("--installed", Finished(status=0, stdout=b"")),
    )),
)
def test_an_incomplete_cargo_description_cannot_key_a_pass(
    tmp_path: Path,
    flag: str,
    unavailable: Finished,
) -> None:
    project = repository(tmp_path)
    crate(project, source="pub fn count() -> u8 { 5 }")

    def missing(request: Invocation) -> Effect[Finished]:
        if flag in request.argv:
            return settled(Ok(unavailable))
        return SUBPROCESSES.run(request)

    given = real(project, tools=Tools(run=missing, locate=installed))
    assert value(digest(given) > runtime.run) is None
    assert not (project / "Cargo.lock").exists()
