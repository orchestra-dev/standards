from pathlib import Path

import pytest
from checks.plan.declaration import Finished, Invocation, Tools
from checks.runtime.process import SUBPROCESSES
from standards_testkit.fakes import installed
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import FrozenList
from std.effect import Effect, settled
from std.result import Ok, value

from standards_rust.languages.resolved_inputs import digest
from tests.crates import MANIFEST, crate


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
    given = real(project, tools=SUBPROCESSES)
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


def test_whole_part_inputs_include_untracked_nested_configuration(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(project, source="pub fn count() -> u8 { 5 }")
    _ = (project / ".gitignore").write_text("src/.rustfmt.toml\n")
    given = real(project, tools=SUBPROCESSES)
    before = value(digest(given) > runtime.run)
    assert before is not None
    _ = (project / "src/.rustfmt.toml").write_text("max_width = 100\n")
    changed = value(digest(given) > runtime.run)
    assert changed is not None
    assert changed != before
    _ = (project / "src/.rustfmt.toml").write_text("max_width = 70\n")
    assert value(digest(given) > runtime.run) != changed
