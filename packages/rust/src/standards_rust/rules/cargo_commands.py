import re
from enum import Enum
from re import MULTILINE
from typing import Final
lazy from collections.abc import Iterable

from checks.plan.tools import PLACEHOLDER
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from checks.base.pins import Pins
lazy from checks.plan.tools import Tool

PROPTEST: Final = "PROPTEST_CASES"
PROPTEST_SEED: Final = "PROPTEST_RNG_SEED"
PROPTEST_ALGORITHM: Final = "PROPTEST_RNG_ALGORITHM"
PROPTEST_PERSISTENCE: Final = "PROPTEST_DISABLE_FAILURE_PERSISTENCE"
PROPTEST_GATE: Final = FrozenOrderedDict.of({
    PROPTEST: "1024",
    PROPTEST_SEED: "1",
    PROPTEST_ALGORITHM: "cc",
    PROPTEST_PERSISTENCE: "1",
})
PROPTEST_MUTATION: Final = PROPTEST_GATE | FrozenOrderedDict.of({
    PROPTEST: "32"
})
PROPTEST_EXPLORE: Final = PROPTEST_GATE | FrozenOrderedDict.of({
    PROPTEST: "100000",
})
LIBRARY: Final = "lib.rs"
SOURCES: Final = "src"
NEXTEST: Final = "nextest"
MUTATED: Final = FrozenOrderedSet((0, 2, 3))
MUTANTS_PROFILE: Final = re.compile(r"^\[profile\.mutants\]", MULTILINE)


def wraps_sccache(environment: OrderedMapping[str, str]) -> bool:
    incremental = environment.get("CARGO_INCREMENTAL", "0") != "0"
    return "RUSTC_WRAPPER" not in environment and not incremental


def package_filter(selected: Iterable[str]) -> FrozenList[str]:
    expression = " | ".join(f"package(={name})" for name in selected)
    return FrozenList(("-E", expression)) if expression else FrozenList()


def nextest_argv(
    cargo: Iterable[str],
    *,
    selected: Iterable[str],
    config: str,
) -> FrozenList[str]:
    return FrozenList((
        *cargo,
        NEXTEST,
        "run",
        "--workspace",
        *package_filter(selected),
        "--no-fail-fast",
        "--no-tests=warn",
        "--hide-progress-bar",
        "--status-level",
        "pass",
        "--tool-config-file",
        f"standards:{config}",
        "--final-status-level",
        "flaky",
        "--run-ignored",
        "all",
    ))


def mutation_options(config: str, *, manifest: str | None) -> FrozenList[str]:
    profiled = manifest is not None and MUTANTS_PROFILE.search(manifest)
    return FrozenList((
        "--config",
        config,
        *(() if profiled else ("--profile", "test")),
    ))


def mutants_flags(
    options: Iterable[str],
    *,
    selected: Iterable[str],
) -> FrozenList[str]:
    return FrozenList((
        *options,
        *(word for name in selected for word in ("--package", name)),
        "--test-tool",
        NEXTEST,
    ))


class SourceLocation(Enum):
    IN_SOURCE_TREE = "in_source_tree"
    OUTSIDE_SOURCE_TREE = "outside_source_tree"


def library_file(name: str, *, location: SourceLocation) -> bool:
    return location is SourceLocation.IN_SOURCE_TREE and name == LIBRARY


def sources_below(name: str, *, location: SourceLocation) -> SourceLocation:
    return SourceLocation.IN_SOURCE_TREE if name == SOURCES else location


def program_of(tool: Tool) -> str:
    first, *rest = tool.version
    return "-".join((first, *rest[:1])) if first == "cargo" else first


def install_fix(program: str, *, tools: Iterable[Tool], pins: Pins) -> str:
    found = next((tool for tool in tools if program_of(tool) == program), None)
    if found is None:
        return f"install {program}"
    pinned = pins.version(found.pin)
    return f"run {found.install.replace(PLACEHOLDER, pinned)}"
