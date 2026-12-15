from typing import Final, final

from checks.base.pins import PinName, Pins
from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from checks.base.collections import ReadableMapping

LOCKED: Final[FrozenOrderedDict[str, PinName]] = FrozenOrderedDict.of({
    "@cloudflare/oxlint-config": "CLOUDFLARE_OXLINT_CONFIG",
    "@effect/tsgo": "EFFECT_TSGO",
    "knip": "KNIP",
    "oxfmt": "OXFMT",
    "oxlint": "OXLINT",
    "oxlint-tsgolint": "OXLINT_TSGOLINT",
    "typescript": "TYPESCRIPT",
})


@final
@record
class Lock:
    declared: ReadableMapping[str, str]
    resolved: ReadableMapping[str, str]


def lock_mismatch(lock: Lock, *, pins: Pins) -> str | None:
    for package, name in LOCKED.items():
        pin = pins.version(name)
        found = (lock.declared.get(package), lock.resolved.get(package))
        if found != (pin, pin):
            locked = " and ".join(
                FrozenOrderedSet(version or "nothing" for version in found),
            )
            return f"locks {package} at {locked}, not {name}={pin}"
    return None
