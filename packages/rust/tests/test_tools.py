from pathlib import PurePosixPath
from typing import Final, Literal
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import Path

import pytest
from checks.cli import blocked, host, started_run
from checks.plan.declaration import Finished
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.plan.tools import Tool
from checks.runtime.installed_tools import RUNTIME
from checks.runtime.package import languages
from checks.runtime.runner import prepared
from standards_testkit.helpers import PINS, STANDARDS, ok, pinned
from standards_testkit.shells import AT_PINS, faked, shell
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.sides import Language
lazy from checks.plan.declaration import Invocation, Tools

from standards_rust.languages import rust
from standards_rust.rules.cargo_commands import install_fix, program_of

NODE: Final = Tool(
    pin="NODE",
    version=FrozenList(("node", "--version")),
    install="nvm install {}, or another way to put Node {} on PATH",
)


def test_a_cargo_subcommand_is_the_program_cargo_runs() -> None:
    nextest = Tool(
        pin="NEXTEST",
        version=FrozenList(("cargo", "nextest", "--version")),
        install="",
    )
    assert program_of(nextest) == "cargo-nextest"
    assert (
        program_of(Tool(pin="RUST", version=FrozenList(("cargo",)), install=""))
        == "cargo"
    )
    assert program_of(NODE) == "node"


def test_a_missing_tool_s_fix_runs_its_pinned_install() -> None:
    nextest = Tool(
        pin="NEXTEST",
        version=FrozenList(("cargo", "nextest", "--version")),
        install="cargo install --locked cargo-nextest@{}",
    )
    pins = pinned(
        FrozenOrderedDict.of({"NEXTEST": "0.9.152", "NODE": "26.13.1"})
    )
    tools = FrozenList((NODE, nextest))
    assert install_fix("cargo-nextest", tools=tools, pins=pins) == (
        "run cargo install --locked cargo-nextest@0.9.152"
    )
    assert install_fix("node", tools=tools, pins=pins) == (
        "run nvm install 26.13.1, or another way to put Node 26.13.1 on PATH"
    )


def test_a_tool_without_a_declaration_is_installed_by_name() -> None:
    assert install_fix("cargo", tools=FrozenList((NODE,)), pins=PINS) == (
        "install cargo"
    )


PROJECT: Final = STANDARDS.as_posix()


def pins_checked(language: Language, project: str = PROJECT) -> Iterator[str]:
    loaded = languages().get(language)
    assert loaded is not None
    profile = ok(loaded())
    declared = ok(profile.tools(PROJECT, project=project))
    return (tool.pin for tool in (*RUNTIME, *declared))


def test_every_declared_tool_names_a_pin() -> None:
    declared = ok(rust.tools("home", project="home"))
    assert all(PINS.version(tool.pin) for tool in declared)
    assert all(tool.version and tool.template(PINS) for tool in declared)


def test_the_run_checks_the_pins_of_every_tool() -> None:
    assert FrozenList(pins_checked("rust")) == (
        "UV",
        "PYTHON",
        "RUST",
        "NEXTEST",
        "SCCACHE",
        "CARGO_MUTANTS",
        "CARGO_MACHETE",
        "SCC",
    )


def test_a_project_with_its_own_toolchain_needs_no_rust_pin(
    tmp_path: Path,
) -> None:
    write(tmp_path, files=FrozenOrderedDict.of({"rust-toolchain.toml": ""}))
    assert "RUST" not in pins_checked("rust", tmp_path.as_posix())


RUSTUP: Final = (
    "rustup toolchain install {} --component clippy,rustfmt,rust-analyzer,rustc-dev,llvm-tools-preview"
    f" --target {rust.CORE_TARGET}"
)


def test_the_language_names_the_command_that_installs_each_tool() -> None:
    assert FrozenList(
        tool.template(PINS) for tool in ok(rust.tools("/s", project="/p"))
    ) == (
        RUSTUP,
        "cargo install --locked cargo-nextest@{}",
        "cargo install --locked sccache@{}",
        "cargo install --locked cargo-mutants@{}",
        "cargo install --locked cargo-machete@{}",
        "go install github.com/boyter/scc/v4@v{}",
    )


def test_the_language_probes_each_tool_for_its_version() -> None:
    assert FrozenList(
        tool.version for tool in ok(rust.tools("/s", project="/p"))
    ) == (
        ("rustup", "which", "--toolchain", "{}", "rust-analyzer"),
        ("cargo", "nextest", "--version"),
        ("sccache", "--version"),
        ("cargo", "mutants", "--version"),
        ("cargo", "machete", "--version"),
        ("scc", "--version"),
    )


def absent_extras(request: Invocation) -> Finished:
    match request.argv:
        case ("sccache", *_) | ("cargo", "nextest" | "machete" | "mutants", *_):
            return Finished(status=127)
        case _:
            return AT_PINS.run(request)


def rust_blocked(
    root: Path,
    *,
    checks: Iterable[str],
    tools: Tools,
    mode: Literal["queue", "run"] = "queue",
) -> bool:
    given = shell(root, tools=tools)
    part = Part(
        language="rust",
        path=PurePosixPath(),
        checks=FrozenList(checks),
    )
    selection = Selection(mode=mode, checks=part.checks or None)
    started = started_run(
        rust.LANGUAGE,
        part=part,
        selection=selection,
        shell=given,
        pins=PINS,
    )
    ready = prepared(started, host=host(given, pins=PINS))
    return blocked(ready, part=part, shell=given)


@pytest.mark.parametrize("mode", FrozenList(("queue", "run")))
def test_a_part_probes_the_tools_of_its_chosen_checks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mode: Literal["queue", "run"],
) -> None:
    tools = faked(absent_extras, "sccache")
    assert not rust_blocked(
        tmp_path, checks=("format", "lint"), tools=tools, mode=mode
    )
    assert not capsys.readouterr().err
    assert rust_blocked(tmp_path, checks=("test",), tools=tools, mode=mode)
    message = capsys.readouterr().err
    assert f"NEXTEST={PINS.NEXTEST}" in message
    assert f"cargo install --locked cargo-nextest@{PINS.NEXTEST}" in message
    assert rust_blocked(
        tmp_path, checks=("unused-dependencies",), tools=tools, mode=mode
    )
    assert f"CARGO_MACHETE={PINS.CARGO_MACHETE}" in capsys.readouterr().err


def test_a_broken_installed_cache_fails_its_pin_probe(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert rust_blocked(tmp_path, checks=("lint",), tools=faked(absent_extras))
    assert f"SCCACHE={PINS.SCCACHE}" in capsys.readouterr().err


def test_a_command_keeps_its_tools_when_the_language_test_is_excluded(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[check]]\nname = "suites"\ncommand = ["cargo", "nextest", "list"]\ntools = ["NEXTEST"]\npaths = ["src"]\n',
        }),
    )
    assert rust_blocked(
        tmp_path, checks=("format",), tools=faked(absent_extras, "sccache")
    )
    assert f"NEXTEST={PINS.NEXTEST}" in capsys.readouterr().err
