from pathlib import Path
from typing import Final

import pytest
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, STANDARDS, ok, pin_files
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from checks.base.pins import is_pin
from checks.plan.tools import CachePlatform, Tool, at_pin, cache_parts, mismatch
from checks.runtime.installed_tools import read_pins

NODE: Final = Tool(
    pin="NODE",
    version=FrozenList(("node", "--version")),
    install="nvm install {}, or another way to put Node {} on PATH",
)


@pytest.mark.parametrize(
    "found",
    FrozenList(("v26.13.1", "node 26.13.1 (x64)", "26.13.1", "tool-26.13.1")),
)
def test_a_version_at_the_pin_is_found_anywhere_in_the_line(found: str) -> None:
    assert at_pin(found, pin="26.13.1")


@pytest.mark.parametrize(
    "found",
    FrozenList((
        "v26.13.10",
        "126.13.1",
        "26.13.1.2",
        "0.26.13.1",
        "26x13y1",
        "",
    )),
)
def test_a_longer_or_different_version_is_not_at_the_pin(found: str) -> None:
    assert not at_pin(found, pin="26.13.1")


def test_a_tool_at_its_pin_gives_no_mismatch() -> None:
    assert (
        mismatch(NODE, pins=PINS, found="v26.13.1", source="package.json")
        is None
    )


def test_a_mismatch_names_the_tool_the_pin_and_the_install_command() -> None:
    assert mismatch(
        NODE,
        pins=PINS,
        found="v22.23.5",
        source="/standards/package.json",
    ) == (
        "v22.23.5 is not NODE=26.13.1 from /standards/package.json; install it"
        " with: nvm install 26.13.1, or another way to put Node 26.13.1 on"
        " PATH"
    )


def test_windows_caches_under_the_local_app_data() -> None:
    variables = FrozenOrderedDict.of({
        "LOCALAPPDATA": "/local",
        "XDG_CACHE_HOME": "/xdg",
    })
    found = cache_parts(variables, home="/home", platform=CachePlatform.WINDOWS)
    assert found == ("/local", "standards")
    assert cache_parts(
        variables, home="/home", platform=CachePlatform.POSIX
    ) == (
        "/xdg",
        "standards",
    )


def test_without_a_cache_variable_the_cache_is_in_the_home() -> None:
    empty = FrozenOrderedDict.of({"LOCALAPPDATA": "", "XDG_CACHE_HOME": ""})
    expected = ("/home", ".cache", "standards")
    assert (
        cache_parts(empty, home="/home", platform=CachePlatform.WINDOWS)
        == expected
    )
    assert cache_parts(
        FrozenOrderedDict.of({"LOCALAPPDATA": "/local"}),
        home="/home",
        platform=CachePlatform.POSIX,
    ) == (expected)


def test_the_lock_owns_import_linter() -> None:
    assert ok(read_pins(STANDARDS)).IMPORT_LINTER == "2.17"


def test_common_budgets_are_read_from_the_shipped_policy(
    tmp_path: Path,
) -> None:
    files = pin_files()
    checks = files.get("checks.toml", "").replace(
        "mutation = 120", "mutation = 73"
    )
    write(
        tmp_path, files=FrozenOrderedDict.of({**files, "checks.toml": checks})
    )
    pins = ok(read_pins(tmp_path))
    assert pins.budgets.mutation == 73
    assert pins.budgets.gate == 300
    assert not is_pin("budgets")
    assert pins.versions() == PINS.versions()


@pytest.mark.parametrize(
    "assignment",
    FrozenList((
        "",
        "fast = false",
        "fast = 0",
        "fast = -1",
        "fast = 1.1",
        'fast = "5"',
        "extra = 3",
    )),
)
def test_shipped_budgets_require_positive_integers(
    tmp_path: Path,
    assignment: str,
) -> None:
    files = pin_files()
    checks = files.get("checks.toml", "").replace("fast = 180", assignment)
    write(
        tmp_path, files=FrozenOrderedDict.of({**files, "checks.toml": checks})
    )
    found = read_pins(tmp_path)
    assert isinstance(found, Err)
    assert "budgets" in found.error.message


def test_a_standalone_tool_cannot_duplicate_a_lock_pin(tmp_path: Path) -> None:
    files = pin_files()
    checks = files.get("checks.toml", "")
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            **files,
            "checks.toml": checks
            + 'IMPORT_LINTER = { version = "2.15", install = "install-import-linter" }\n',
        }),
    )
    found = read_pins(tmp_path)
    assert isinstance(found, Err)
    assert "IMPORT_LINTER is already pinned by uv.lock" in found.error.message
    assert_names_the_fix(found.error.message)


@pytest.mark.parametrize("found", FrozenList((None, "scc 4.0.0")))
def test_a_standalone_tool_names_the_declared_install_command(
    tmp_path: Path,
    found: str | None,
) -> None:
    files = pin_files()
    checks = files.get("checks.toml", "").replace(
        "go install github.com/boyter/scc/v4@v{}",
        "install-scc {}",
    )
    write(
        tmp_path, files=FrozenOrderedDict.of({**files, "checks.toml": checks})
    )
    tool = Tool(
        pin="SCC",
        version=FrozenList(("scc", "--version")),
        install="old command",
    )
    pins = ok(read_pins(tmp_path))
    message = mismatch(
        tool,
        pins=pins,
        found=found,
        source=str(tmp_path / "checks.toml"),
    )
    assert message is not None
    assert message.endswith("install it with: install-scc 4.1.0")
