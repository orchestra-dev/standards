from typing import Final

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_rust.rules.cargo_commands import (
    LIBRARY,
    MUTATED,
    NEXTEST,
    PROPTEST_GATE,
    SOURCES,
    SourceLocation,
    library_file,
    mutants_flags,
    mutation_options,
    nextest_argv,
    package_filter,
    sources_below,
    wraps_sccache,
)

CARGO: Final = FrozenList(("cargo", "+nightly"))
CONFIG: Final = "/standards/packages/rust/config/mutants.toml"


def test_the_property_tests_run_their_release_cases() -> None:
    assert (
        FrozenOrderedDict.of({
            "PROPTEST_CASES": "1024",
            "PROPTEST_RNG_SEED": "1",
            "PROPTEST_RNG_ALGORITHM": "cc",
            "PROPTEST_DISABLE_FAILURE_PERSISTENCE": "1",
        })
        == PROPTEST_GATE
    )


def test_the_package_filter_selects_each_package() -> None:
    assert package_filter(()) == FrozenList()
    assert package_filter(("app",)) == FrozenList(("-E", "package(=app)"))
    assert package_filter(("app", "core")) == FrozenList((
        "-E",
        "package(=app) | package(=core)",
    ))


def test_nextest_runs_the_selection_with_the_standard_config() -> None:
    common = ("cargo", "+nightly", "nextest", "run", "--workspace")
    rest = (
        "--no-fail-fast",
        "--no-tests=warn",
        "--hide-progress-bar",
        "--status-level",
        "pass",
        "--tool-config-file",
        "standards:/logs/nextest.toml",
        "--final-status-level",
        "flaky",
        "--run-ignored",
        "all",
    )
    assert NEXTEST == "nextest"
    assert nextest_argv(
        CARGO,
        selected=(),
        config="/logs/nextest.toml",
    ) == FrozenList((*common, *rest))
    assert nextest_argv(
        CARGO,
        selected=("app",),
        config="/logs/nextest.toml",
    ) == FrozenList((*common, "-E", "package(=app)", *rest))


def test_mutation_options_use_the_test_profile_unless_one_is_declared() -> None:
    with_test = FrozenList(("--config", CONFIG, "--profile", "test"))
    assert mutation_options(CONFIG, manifest=None) == with_test
    assert mutation_options(CONFIG, manifest="") == with_test
    assert mutation_options(CONFIG, manifest="[profile.release]\n") == with_test
    assert (
        mutation_options(CONFIG, manifest="x = '[profile.mutants]'\n")
        == with_test
    )
    assert mutation_options(
        CONFIG,
        manifest="[package]\n\n[profile.mutants]\ninherits = 'test'\n",
    ) == FrozenList(("--config", CONFIG))


def test_mutants_flags_name_the_tester_and_each_package() -> None:
    assert FrozenOrderedSet((0, 2, 3)) == MUTATED
    assert mutants_flags((), selected=()) == FrozenList((
        "--test-tool",
        "nextest",
    ))
    assert mutants_flags(
        ("--config", CONFIG),
        selected=("core", "app"),
    ) == FrozenList((
        "--config",
        CONFIG,
        "--package",
        "core",
        "--package",
        "app",
        "--test-tool",
        "nextest",
    ))


def test_a_library_is_a_lib_rs_below_a_src_folder() -> None:
    assert (LIBRARY, SOURCES) == ("lib.rs", "src")
    assert library_file("lib.rs", location=SourceLocation.IN_SOURCE_TREE)
    assert not library_file(
        "lib.rs", location=SourceLocation.OUTSIDE_SOURCE_TREE
    )
    assert not library_file("main.rs", location=SourceLocation.IN_SOURCE_TREE)
    assert (
        sources_below("src", location=SourceLocation.OUTSIDE_SOURCE_TREE)
        is SourceLocation.IN_SOURCE_TREE
    )
    assert (
        sources_below("nested", location=SourceLocation.IN_SOURCE_TREE)
        is SourceLocation.IN_SOURCE_TREE
    )
    assert (
        sources_below("tests", location=SourceLocation.OUTSIDE_SOURCE_TREE)
        is SourceLocation.OUTSIDE_SOURCE_TREE
    )


def test_sccache_wraps_only_a_plain_build() -> None:
    assert wraps_sccache(FrozenOrderedDict[str, str]())
    assert wraps_sccache(FrozenOrderedDict.of({"CARGO_INCREMENTAL": "0"}))
    assert not wraps_sccache(FrozenOrderedDict.of({"CARGO_INCREMENTAL": "1"}))
    assert not wraps_sccache(FrozenOrderedDict.of({"RUSTC_WRAPPER": "other"}))
    assert not wraps_sccache(FrozenOrderedDict.of({"RUSTC_WRAPPER": ""}))
