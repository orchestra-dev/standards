from typing import Final
lazy from collections.abc import Iterator
lazy from pathlib import Path

from checks.plan.tools import Tool
from checks.runtime.installed_tools import RUNTIME
from checks.runtime.package import languages
from standards_testkit.helpers import PINS, STANDARDS, ok, pinned
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.sides import Language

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
    declared = ok(ok(loaded()).tools(STANDARDS.as_posix(), project=project))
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
