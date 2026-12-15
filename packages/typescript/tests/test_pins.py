from typing import TypedDict
lazy from collections.abc import Mapping
lazy from pathlib import Path

import pytest
from standards_testkit.helpers import PINS, STANDARDS, decode_json
from std.collections import FrozenOrderedDict
from std.schema import JsonValue
lazy from checks.base.pins import PinName

from standards_typescript.rules.config_data import json_table
from standards_typescript.rules.tool_lock import LOCKED


class NpmLock(TypedDict, extra_items=JsonValue):
    packages: Mapping[str, Mapping[str, JsonValue]]


def npm_file(path: str) -> Path:
    return STANDARDS / "packages/typescript/config" / path


@pytest.mark.parametrize(("package", "pin"), LOCKED.items())
def test_npm_install_uses_the_tool_pin(package: str, pin: PinName) -> None:
    expected = PINS.version(pin)
    lock = decode_json(
        npm_file("tools/package-lock.json").read_text(encoding="utf-8"),
        schema=NpmLock,
    )
    packages = lock.get("packages")
    root = packages.get("")
    assert root is not None
    declared = json_table(root.get("dependencies"))
    assert declared.get(package) == expected, "lock declaration"
    installed = packages.get(f"node_modules/{package}")
    assert installed is not None
    assert installed.get("version") == expected, "lock resolution"
    manifest = decode_json(
        npm_file("tools/package.json").read_text(encoding="utf-8"),
        schema=dict[str, JsonValue],
    )
    manifest_pins = json_table(manifest.get("dependencies"))
    assert manifest_pins.get(package) == expected, "manifest"


def test_package_fragment_uses_the_tool_pins() -> None:
    fragment = decode_json(
        npm_file("package.fragment.json").read_text(encoding="utf-8"),
        schema=dict[str, JsonValue],
    )
    assert fragment.get("dependencies") == FrozenOrderedDict.of({
        "effect": PINS.EFFECT,
    })
    assert fragment.get("devDependencies") == FrozenOrderedDict.of({
        "@effect/vitest": PINS.EFFECT,
        "@stryker-mutator/core": PINS.STRYKER,
        "@stryker-mutator/vitest-runner": PINS.STRYKER,
        "@vitest/coverage-v8": PINS.VITEST,
        "knip": PINS.KNIP,
        "typescript": PINS.TYPESCRIPT,
        "vitest": PINS.VITEST,
    })
