from collections.abc import Mapping
from typing import Final

import pytest
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, STANDARDS, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok

from checks.plan.tools import CachePlatform, Tool, at_pin, cache_parts, mismatch
from checks.runtime.decoder import decode_env
from checks.runtime.pins import decode_pins

NODE: Final = Tool(
    pin="NODE",
    version=FrozenList(("node", "--version")),
    install="nvm install {}, or another way to put Node {} on PATH",
)


def test_tools_env_decodes_into_every_version_it_pins() -> None:
    lines = "".join(
        f"{name}={pinned}\n" for name, pinned in PINS.versions().items()
    )
    assert decode_pins(f"# a comment\n{lines}lower=1\n") == Ok(PINS)


def test_each_pin_reads_its_own_line_of_tools_env() -> None:
    text = (STANDARDS / "tools.env").read_text(encoding="utf-8")
    assert ok(decode_env(text, Mapping[str, str])) == PINS.versions()


def test_tools_env_pinning_another_tool_is_invalid() -> None:
    lines = "".join(
        f"{name}={pinned}\n" for name, pinned in PINS.versions().items()
    )
    found = decode_pins(f"{lines}GHOST=1\n")
    assert isinstance(found, Err)
    assert_names_the_fix(found.error.message)


def test_tools_env_missing_a_pin_is_invalid() -> None:
    found = decode_pins("UV=0.13.8\n")
    assert isinstance(found, Err)
    assert_names_the_fix(found.error.message)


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
        mismatch(NODE, pins=PINS, found="v26.13.1", source="tools.env") is None
    )


def test_a_mismatch_names_the_tool_the_pin_and_the_install_command() -> None:
    assert mismatch(
        NODE,
        pins=PINS,
        found="v22.23.5",
        source="/standards/tools.env",
    ) == (
        "v22.23.5 is not NODE=26.13.1 from /standards/tools.env; install it"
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
