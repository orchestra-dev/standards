from enum import Enum, auto
from re import escape, search
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from checks.base.pins import PinName, Pins
from checks.plan.selection import chosen_checks, chosen_command_checks
lazy from checks.plan.command_checks import CommandCheck
lazy from checks.plan.declaration import Check
lazy from checks.plan.selection import Mode, Selection

PLACEHOLDER: Final = "{}"
MUTATION_ONLY: Final = FrozenOrderedSet("CARGO_MUTANTS", "STRYKER")
MUTATION_TOOLS: Final = FrozenOrderedSet(
    *MUTATION_ONLY,
    "UV",
    "PYTHON",
    "RUST",
    "NEXTEST",
    "NODE",
    "VITEST",
    "EFFECT",
)


class Availability(Enum):
    REQUIRED = auto()
    IF_INSTALLED = auto()


@final
@record
class Tool:
    pin: PinName
    version: FrozenList[str]
    install: str = ""
    availability: Availability = Availability.REQUIRED

    def template(self, pins: Pins) -> str:
        return install_template(self.pin, pins=pins, fallback=self.install)


def install_template(pin: PinName, *, pins: Pins, fallback: str) -> str:
    return pins.installs.get(pin, fallback)


def installation(pin: PinName, *, pins: Pins, fallback: str = "") -> str:
    return install_template(pin, pins=pins, fallback=fallback).replace(
        PLACEHOLDER, pins.version(pin)
    )


def unused_pins(
    selection: Selection,
    *,
    checks: OrderedSequence[Check],
    commands: OrderedSequence[CommandCheck],
) -> OrderedSet[PinName]:
    if selection.checks is None or selection.mode == "mutate":
        return FrozenOrderedSet()
    offered: FrozenOrderedSet[PinName] = FrozenOrderedSet.of(
        pin for check in checks for pin in check.tools
    )
    wanted: FrozenOrderedSet[PinName] = FrozenOrderedSet.of(
        pin
        for check in (
            *chosen_checks(selection, checks=checks),
            *chosen_command_checks(selection, command_checks=commands),
        )
        for pin in check.tools
    )
    return offered - wanted


def probed(
    mode: Mode,
    *,
    tools: Iterable[Tool],
    unused: OrderedSet[PinName],
) -> Iterator[Tool]:
    match mode:
        case "verify":
            return iter(())
        case "mutate":
            return (tool for tool in tools if tool.pin in MUTATION_TOOLS)
        case _:
            return (
                tool
                for tool in tools
                if tool.pin not in MUTATION_ONLY and tool.pin not in unused
            )


def at_pin(found: str, *, pin: str) -> bool:
    pattern = rf"[^0-9.]{escape(pin)}[^0-9.]"
    return search(pattern, f" {found} ") is not None


def probe(tool: Tool, *, pins: Pins) -> Iterator[str]:
    pin = pins.version(tool.pin)
    return (word.replace(PLACEHOLDER, pin) for word in tool.version)


def mismatch(
    tool: Tool,
    *,
    pins: Pins,
    found: str | None,
    source: str,
) -> str | None:
    pin = pins.version(tool.pin)
    if found is not None and at_pin(found, pin=pin):
        return None
    install = installation(tool.pin, pins=pins, fallback=tool.install)
    seen = found if found is not None else "nothing"
    return (
        f"{seen} is not {tool.pin}={pin} from {source}; install it with:"
        f" {install}"
    )


class CachePlatform(Enum):
    WINDOWS = auto()
    POSIX = auto()


def cache_parts(
    variables: OrderedMapping[str, str],
    *,
    home: str,
    platform: CachePlatform,
) -> FrozenList[str]:
    local = variables.get("LOCALAPPDATA")
    if local and platform is CachePlatform.WINDOWS:
        return FrozenList(local, "standards")
    xdg = variables.get("XDG_CACHE_HOME")
    return FrozenList.of(
        (xdg, "standards") if xdg else (home, ".cache", "standards"),
    )
