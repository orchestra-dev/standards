from typing import Final

import pytest
from checks.base.schema import EMPTY_MAPPING
from standards_testkit.helpers import PINS
from standards_typescript.rules.tool_lock import LOCKED, Lock, lock_mismatch
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.collections import ReadableMapping
lazy from checks.base.pins import PinName

PINNED: Final = FrozenOrderedDict(
    (package, PINS.version(name)) for package, name in LOCKED.items()
)


def lock_at(
    declared: ReadableMapping[str, str], resolved: ReadableMapping[str, str]
) -> Lock:
    return Lock(
        declared=FrozenOrderedDict(declared.items()),
        resolved=FrozenOrderedDict(resolved.items()),
    )


def without(package: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (name, pin) for name, pin in PINNED.items() if name != package
    )


def test_a_lock_of_every_tool_at_its_pin_matches() -> None:
    assert lock_mismatch(lock_at(PINNED, PINNED), pins=PINS) is None


@pytest.mark.parametrize(("package", "name"), FrozenList(LOCKED.items()))
def test_each_tool_is_checked_against_its_own_pin(
    package: str,
    name: PinName,
) -> None:
    pin = PINS.version(name)
    off = PINNED | FrozenOrderedDict.of({package: "9.9.9"})
    assert lock_mismatch(lock_at(off, PINNED), pins=PINS) == (
        f"locks {package} at 9.9.9 and {pin}, not {name}={pin}"
    )
    assert lock_mismatch(lock_at(PINNED, off), pins=PINS) == (
        f"locks {package} at {pin} and 9.9.9, not {name}={pin}"
    )


def test_a_tool_off_its_pin_on_both_sides_names_the_version_once() -> None:
    off = PINNED | FrozenOrderedDict.of({"knip": "9.9.9"})
    pin = PINS.KNIP
    assert lock_mismatch(lock_at(off, off), pins=PINS) == (
        f"locks knip at 9.9.9, not KNIP={pin}"
    )


def test_the_first_tool_off_its_pin_is_named() -> None:
    off = PINNED | FrozenOrderedDict.of({
        "knip": "9.9.9",
        "typescript": "9.9.9",
    })
    pin = PINS.KNIP
    assert lock_mismatch(lock_at(off, PINNED), pins=PINS) == (
        f"locks knip at 9.9.9 and {pin}, not KNIP={pin}"
    )


def test_a_tool_neither_declared_nor_resolved_is_locked_at_nothing() -> None:
    gone = without("oxfmt")
    pin = PINS.OXFMT
    assert lock_mismatch(lock_at(gone, gone), pins=PINS) == (
        f"locks oxfmt at nothing, not OXFMT={pin}"
    )


def test_a_lock_that_declares_nothing_locks_the_first_tool_at_nothing() -> None:
    (first, name), *_ = LOCKED.items()
    pin = PINS.version(name)
    expected = f"locks {first} at nothing and {pin}, not {name}={pin}"
    assert lock_mismatch(lock_at(EMPTY_MAPPING, PINNED), pins=PINS) == expected
