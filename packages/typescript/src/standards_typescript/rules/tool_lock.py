from typing import Final, final
lazy from collections.abc import Mapping

from checks.base.pins import NPM_TOOLS, PinName, Pins
from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.record import record

LOCKED: Final[FrozenOrderedDict[str, PinName]] = FrozenOrderedDict(
    (package, pin) for pin, package in NPM_TOOLS.items()
)


@final
@record
class Lock:
    declared: Mapping[str, str]
    resolved: Mapping[str, str]


def lock_mismatch(lock: Lock, *, pins: Pins) -> str | None:
    for package, name in LOCKED.items():
        pin = pins.version(name)
        declared = lock.declared.get(package)
        resolved = lock.resolved.get(package)
        if declared not in {"*", pin} or resolved != pin:
            locked = " and ".join(
                FrozenOrderedSet(
                    version or "nothing"
                    for version in (declared, resolved)
                    if version != "*"
                ),
            )
            return f"locks {package} at {locked}, not {name}={pin}"
    return None
