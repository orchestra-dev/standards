from pathlib import Path
from typing import Final, Literal
lazy from collections.abc import Iterator

import pytest
from checks.plan.declaration import NO_TOOLS
from checks.plan.tools import Tool, install_template
from checks.runtime.installed_tools import RUNTIME, unpinned
from checks.runtime.package import languages
from standards_testkit import shells
from standards_testkit.helpers import PINS, STANDARDS, ok
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.sides import Language

from standards_typescript.languages import typescript

FIXTURE: Final = (
    STANDARDS
    / "packages/typescript/src/standards_typescript/config/fixtures/compliant"
).as_posix()


def pins_checked(language: Language) -> Iterator[str]:
    loaded = languages().get(language)
    assert loaded is not None
    declared_tools = ok(loaded()).tools(STANDARDS.as_posix(), project=FIXTURE)
    declared = ok(declared_tools)
    return (tool.pin for tool in (*RUNTIME, *declared))


def test_every_declared_tool_names_a_pin() -> None:
    declared = ok(typescript.tools("home", project=FIXTURE))
    assert all(PINS.version(tool.pin) for tool in declared)
    assert FrozenList(
        tool.version for tool in declared if isinstance(tool, Tool)
    ) == (("node", "--version"), ("scc", "--version"))


def probed(project: Path, pin: str) -> str:
    declared_tools = typescript.tools(
        STANDARDS.as_posix(), project=str(project)
    )
    probes = FrozenList(tool for tool in ok(declared_tools) if tool.pin == pin)
    shell = shells.shell(project, tools=NO_TOOLS)
    return unpinned(shell, tools=probes, pins=PINS, home=STANDARDS) or ""


STRYKER: Final = (
    "npm install -D @stryker-mutator/core@{} @stryker-mutator/vitest-runner@{}"
)


def test_the_run_checks_the_pins_of_every_tool() -> None:
    assert FrozenList(pins_checked("typescript")) == (
        "UV",
        "PYTHON",
        "NODE",
        "VITEST",
        "EFFECT",
        "EFFECT",
        "STRYKER",
        "SCC",
    )


def test_the_language_names_the_command_that_installs_each_tool() -> None:
    assert FrozenList(
        install_template(tool.pin, pins=PINS, fallback=tool.install)
        for tool in ok(typescript.tools("/s", project=FIXTURE))
    ) == (
        "nvm install {}, or another way to put Node {} on PATH",
        "npm install -D vitest@{} @vitest/coverage-v8@{}",
        "npm install effect@{} && npm install -D @effect/vitest@{}",
        "npm install effect@{} && npm install -D @effect/vitest@{}",
        STRYKER,
        "go install github.com/boyter/scc/v4@v{}",
    )


def test_each_stage_reads_both_installed_effect_versions_without_a_process(
    tmp_path: Path,
) -> None:
    version = f'{{"version":"{PINS.EFFECT}"}}'
    bridge = "node_modules/@effect/vitest/package.json"
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "package.json": '{"devDependencies":{"@effect/vitest":"*"}}',
            "node_modules/effect/package.json": version,
            bridge: version,
        }),
    )
    requested = typescript.tools("/s", project=str(tmp_path))
    declared = ok(requested)
    pins = FrozenList(tool for tool in declared if tool.pin == "EFFECT")
    shell = shells.shell(tmp_path, tools=NO_TOOLS)
    assert unpinned(shell, tools=pins, pins=PINS, home=STANDARDS) is None
    _ = (tmp_path / bridge).write_bytes(b'{"version":"0.1.0"}')
    message = unpinned(shell, tools=pins, pins=PINS, home=STANDARDS)
    assert message
    assert message.startswith("0.1.0 is not EFFECT=")
    (tmp_path / bridge).unlink()
    missing = unpinned(shell, tools=pins, pins=PINS, home=STANDARDS)
    assert missing
    assert missing.startswith("nothing is not EFFECT=")


def test_installed_versions_match_the_whole_pin(tmp_path: Path) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "package.json": '{"devDependencies":{"vitest":"*","@stryker-mutator/core":"*"}}',
            "node_modules/vitest/package.json": f'\ufeff{{"version":"{PINS.VITEST}"}}',
            "node_modules/@stryker-mutator/core/package.json": f'{{"version":"{PINS.STRYKER}"}}',
        }),
    )
    assert not probed(tmp_path, "VITEST")
    assert not probed(tmp_path, "STRYKER")
    package = tmp_path / "node_modules/vitest/package.json"
    prerelease = f"{PINS.VITEST}-rc.1"
    _ = package.write_text(f'{{"version":"{prerelease}"}}', encoding="utf-8")
    assert probed(tmp_path, "VITEST").startswith(f"{prerelease} is not VITEST=")


@pytest.mark.parametrize(
    "contents",
    FrozenList((b"{}", b"{", b'{"version":3}', b'{"version":"\xff"}')),
)
def test_an_unreadable_version_cannot_prove_the_pin(
    tmp_path: Path,
    contents: bytes,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "package.json": '{"dependencies":{"vitest":"*"}}',
            "node_modules/vitest/package.json": f'{{"version":"{PINS.VITEST}"}}',
        }),
    )
    assert not probed(tmp_path, "VITEST")
    _ = (tmp_path / "node_modules/vitest/package.json").write_bytes(contents)
    assert probed(tmp_path, "VITEST").startswith("nothing is not VITEST=")


@pytest.mark.parametrize(
    "dependency",
    FrozenList(("with-effect-vitest", "without-effect-vitest")),
)
def test_effect_is_held_to_its_pin_only_beside_effect_vitest(
    tmp_path: Path,
    *,
    dependency: Literal["with-effect-vitest", "without-effect-vitest"],
) -> None:
    pins = PINS
    effect = '{"version": "4.0.0"}\n'
    bridge = f'{{"version": "{pins.EFFECT}"}}\n'
    used = (
        '{"@effect/vitest": "*"}'
        if dependency == "with-effect-vitest"
        else "{}"
    )
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "package.json": f'{{"devDependencies": {used}}}\n',
            "node_modules/effect/package.json": effect,
            "node_modules/@effect/vitest/package.json": bridge,
        }),
    )
    message = probed(tmp_path, "EFFECT")
    assert ("is not EFFECT=" in message) is (
        dependency == "with-effect-vitest"
    ), message


def test_a_declared_tool_that_is_not_installed_fails_naming_its_install(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "package.json": '{"devDependencies": {"vitest": "*"}}\n',
        }),
    )
    vitest = PINS.VITEST
    message = probed(tmp_path, "VITEST")
    assert message.startswith(f"nothing is not VITEST={vitest} from ")
    install = f"npm install -D vitest@{vitest} @vitest/coverage-v8@{vitest}"
    assert message.endswith(f"install it with: {install}")
