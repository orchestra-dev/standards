from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.plan.declaration import Finished, Invocation, SeparateStreams, Tools
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.fakes import installed
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from standards_testkit.worktrees import repository, tracked
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Effect, settled
from std.result import Ok

from standards_rust.languages import closure_format
from tests.crates import crate

LIB: Final = PurePosixPath("src/lib.rs")
WIDTH: Final = "max_width = 100\n"
SOURCE: Final = """fn normalize(first: u32, second: u32, third: u32, fourth: u32, fifth: u32) -> u32 {
    first + second + third + fourth + fifth
}

pub fn threshold(value: Option<u32>, flags: [bool; 3]) -> Option<u32> {
    let shallow = value.map(|number| normalize(number, number, number.wrapping_add(64), 7, number));
    if flags[0] {
        if flags[1] {
            if flags[2] {
                for _ in 0..1 {
                    return value.map(|number| {
                        normalize(number, number, number.wrapping_add(64), 7, number)
                    });
                }
            }
        }
    }
    shallow
}

pub fn increment(value: Option<u32>) -> Option<u32> {
    value.map(|number| {
        let next = number + 1;
        next
    })
}
"""


def sample(tmp_path: Path) -> Path:
    project = repository(tmp_path)
    crate(project, source=SOURCE)
    _ = (project / "rustfmt.toml").write_text(WIDTH)
    tracked(project)
    return project


def test_pinned_rustfmt_restores_only_the_indented_expression(
    tmp_path: Path,
) -> None:
    project = sample(tmp_path)
    given = real(project, tools=SUBPROCESSES)
    command = ok(
        closure_format.formatter(given, sources=FrozenOrderedSet((LIB,)))
        > runtime.run
    )
    assert command is not None
    restored = ok(
        closure_format.in_file(LIB, context=given, command=command, text=SOURCE)
        > runtime.run
    )
    assert restored == FrozenOrderedSet(((LIB, (11, 37)),))
    assert (project / LIB).read_text() == SOURCE
    assert not (project / "Cargo.lock").exists()


def test_only_the_restored_block_is_removed_from_the_scan(
    tmp_path: Path,
) -> None:
    project = sample(tmp_path)
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        finding.line
        for finding in verdict.findings
        if finding.rule == "closure-block"
    ) == (22,)


def test_cargo_must_visit_the_exact_module(tmp_path: Path) -> None:
    project = sample(tmp_path)
    _ = (project / LIB).write_text(
        'mod first;\n#[rustfmt::skip]\nmod second;\ninclude!("third.rs");\n'
    )
    children = FrozenList(
        PurePosixPath(f"src/{name}.rs") for name in ("first", "second", "third")
    )
    for path in children:
        _ = (project / path).write_text(SOURCE)
    tracked(project)
    given = real(project, tools=SUBPROCESSES)
    assert ok(
        closure_format.selected_files(given, paths=children) > runtime.run
    ) == (PurePosixPath("src/first.rs"),)


def test_untrusted_configuration_cannot_remove_a_finding(
    tmp_path: Path,
) -> None:
    project = sample(tmp_path)
    _ = (project / "src/.rustfmt.toml").write_text(WIDTH)
    given = real(project, tools=SUBPROCESSES)
    assert ok(closure_format.configuration(given) > runtime.run) is None
    (project / "src/.rustfmt.toml").unlink()
    _ = (project / "rustfmt.toml").write_text(
        WIDTH + "format_generated_files = false\n"
    )
    assert ok(closure_format.configuration(given) > runtime.run) is None


def test_cargo_fallback_matches_the_shipped_width(tmp_path: Path) -> None:
    project = sample(tmp_path)
    (project / "rustfmt.toml").unlink()
    given = real(project, tools=SUBPROCESSES)
    assert (
        ok(closure_format.configuration(given) > runtime.run)
        == closure_format.FALLBACK
    )
    assert not ok(
        closure_format.selected_files(given, paths=FrozenList((LIB,)))
        > runtime.run
    )
    assert (project / LIB).read_text() == SOURCE


@pytest.mark.parametrize(
    "reply",
    FrozenList((
        Finished(status=1, stdout=SOURCE.encode()),
        Finished(status=0, stderr=b"warning", stdout=SOURCE.encode()),
        Finished(status=0, stdout=(SOURCE + "\n").encode()),
    )),
)
def test_elision_must_restore_the_whole_file_without_warnings(
    tmp_path: Path,
    reply: Finished,
) -> None:
    project = sample(tmp_path)

    def probe(request: Invocation) -> Finished:
        if request.streams == SeparateStreams(stdin=SOURCE.encode()):
            return Finished(status=0, stdout=SOURCE.encode())
        return reply

    given = real(project, tools=shells.faked(probe))
    assert not ok(
        closure_format.in_file(
            LIB, context=given, command=FrozenList(("rustfmt",)), text=SOURCE
        )
        > runtime.run
    )


def test_changed_source_or_changed_baseline_keeps_the_block(
    tmp_path: Path,
) -> None:
    project = sample(tmp_path)

    def baseline(_: Invocation) -> Finished:
        return Finished(status=0, stdout=SOURCE.encode())

    given = real(project, tools=shells.faked(baseline))
    assert not ok(
        closure_format.in_file(
            LIB,
            context=given,
            command=FrozenList(("rustfmt",)),
            text=SOURCE + "\n",
        )
        > runtime.run
    )
    _ = (project / LIB).write_text(SOURCE + "\n")
    assert not ok(
        closure_format.in_file(
            LIB,
            context=given,
            command=FrozenList(("rustfmt",)),
            text=SOURCE + "\n",
        )
        > runtime.run
    )


@pytest.mark.parametrize(
    "name", FrozenList(("RUSTFMT", "RUSTFMT_CONFIG_PATH", "RUSTFMT_LOG"))
)
def test_an_override_cannot_select_the_formatter(
    tmp_path: Path,
    name: str,
) -> None:
    project = sample(tmp_path)
    given = real(project, tools=SUBPROCESSES)
    changed = replace(
        given,
        environment=given.environment | FrozenOrderedDict.of({name: "other"}),
    )
    assert (
        ok(
            closure_format.formatter(changed, sources=FrozenOrderedSet((LIB,)))
            > runtime.run
        )
        is None
    )


def test_a_different_cargo_formatter_cannot_supply_evidence(
    tmp_path: Path,
) -> None:
    project = sample(tmp_path)

    def changed(request: Invocation) -> Effect[Finished]:
        if "fmt" in request.argv and "--version" in request.argv:
            return settled(Ok(Finished(status=0, stdout=b"rustfmt other")))
        return SUBPROCESSES.run(request)

    given = real(project, tools=Tools(run=changed, locate=installed))
    assert (
        ok(
            closure_format.formatter(given, sources=FrozenOrderedSet((LIB,)))
            > runtime.run
        )
        is None
    )


def test_inconsistent_or_missing_target_editions_are_unproven(
    tmp_path: Path,
) -> None:
    project = sample(tmp_path)
    given = real(project, tools=SUBPROCESSES)
    _ = (project / "src/main.rs").write_text("fn main() {}\n")
    _ = (project / "Cargo.toml").write_text(
        (project / "Cargo.toml").read_text()
        + '\n[[bin]]\nname = "example"\npath = "src/main.rs"\nedition = "2021"\n'
    )
    sources = FrozenOrderedSet((LIB, PurePosixPath("src/main.rs")))
    assert (
        ok(closure_format.formatter(given, sources=sources) > runtime.run)
        is None
    )
    assert (
        ok(
            closure_format.formatter(given, sources=FrozenOrderedSet((LIB,)))
            > runtime.run
        )
        is None
    )
