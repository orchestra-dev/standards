from pathlib import Path
from re import search
from typing import Final, Literal, final
lazy from collections.abc import Iterator

import pytest
from checks.plan.declaration import Finished, Invocation
from checks.runtime.installed_tools import RUNTIME, unpinned
from checks.runtime.package import languages
from standards_testkit import shells
from standards_testkit.helpers import PINS, STANDARDS, decode_json, ok
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from checks.base.sides import Language

from standards_typescript.languages import typescript

FIXTURE: Final = (
    STANDARDS
    / "packages/typescript/src/standards_typescript/config/fixtures/compliant"
).as_posix()


def pins_checked(language: Language) -> Iterator[str]:
    loaded = languages().get(language)
    assert loaded is not None
    declared = ok(ok(loaded()).tools(STANDARDS.as_posix(), project=FIXTURE))
    return (tool.pin for tool in (*RUNTIME, *declared))


def test_every_declared_tool_names_a_pin() -> None:
    declared = ok(typescript.tools("home", project=FIXTURE))
    assert all(PINS.version(tool.pin) for tool in declared)
    assert all(tool.version and tool.template(PINS) for tool in declared)


@final
@record
class Versioned:
    version: str


def required_version(invocation: Invocation) -> Finished:
    *_, script = invocation.argv
    found = search(r"require\('(.+)'\)", script)
    manifest = Path(invocation.cwd) / (found.group(1) if found else "")
    if not manifest.is_file():
        return Finished(status=1)
    printed = decode_json(
        manifest.read_text(encoding="utf-8"),
        schema=Versioned,
    )
    return Finished(status=0, stdout=f"{printed.version}\n".encode())


def probed(project: Path, pin: str) -> str:
    probes = FrozenList(
        tool
        for tool in ok(
            typescript.tools(STANDARDS.as_posix(), project=str(project)),
        )
        if tool.pin == pin
    )
    shell = shells.shell(project, tools=shells.faked(required_version))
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
        tool.template(PINS)
        for tool in ok(typescript.tools("/s", project=FIXTURE))
    ) == (
        "nvm install {}, or another way to put Node {} on PATH",
        "npm install -D vitest@{} @vitest/coverage-v8@{}",
        "npm install effect@{} && npm install -D @effect/vitest@{}",
        "npm install effect@{} && npm install -D @effect/vitest@{}",
        STRYKER,
        "go install github.com/boyter/scc/v4@v{}",
    )


def test_the_language_probes_each_tool_for_its_version() -> None:
    vitest = "require('./node_modules/vitest/package.json')"
    effect = "require('./node_modules/effect/package.json')"
    bridge = "require('./node_modules/@effect/vitest/package.json')"
    stryker = "require('./node_modules/@stryker-mutator/core/package.json')"
    assert FrozenList(
        tool.version for tool in ok(typescript.tools("/s", project=FIXTURE))
    ) == (
        ("node", "--version"),
        ("node", "-p", f"{vitest}.version"),
        ("node", "-p", f"{effect}.version"),
        ("node", "-p", f"{bridge}.version"),
        ("node", "-p", f"{stryker}.version"),
        ("scc", "--version"),
    )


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
