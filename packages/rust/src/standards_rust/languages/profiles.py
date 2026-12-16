from pathlib import Path
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.schema import FrozenTomlValue
from checks.plan.skills import Linter, Profile
from checks.runtime.package import Teaching
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.result import Ok

from standards_rust.languages.payloads import decode_clippy, decode_manifest
from standards_rust.rules.config import NO_LINTS
lazy from standards_rust.rules.clippy import ClippyBan, ClippyConfig
lazy from standards_rust.rules.config import LintLevel, Lints

LEVELS: Final[FrozenList[LintLevel]] = FrozenList((
    "forbid",
    "deny",
    "warn",
    "allow",
))
REASON: Final = "reason"


def named(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def level_lines(lints: Lints, *, level: LintLevel) -> Iterator[str]:
    groups = FrozenList(
        name
        for name, setting in lints.items()
        if setting.level == level and setting.priority < 0
    )
    single = FrozenList(
        name
        for name, setting in lints.items()
        if setting.level == level and setting.priority >= 0
    )
    if groups:
        yield f"Clippy sets the {named(groups)} groups to {level}."
    if single:
        yield f"Clippy sets {named(single)} to {level}."


def reason_of(ban: ClippyBan) -> str:
    return str(ban.options.get(REASON, ""))


def ban_lines(bans: OrderedSequence[ClippyBan]) -> Iterator[str]:
    for reason in sorted(FrozenOrderedSet(map(reason_of, bans))):
        paths = FrozenList(
            str(ban.path) for ban in bans if reason_of(ban) == reason
        )
        yield (
            f"Not {named(paths)}: {reason}."
            if reason
            else f"Not {named(paths)}."
        )


def toml_repr(value: FrozenTomlValue) -> str:
    match value:
        case FrozenList():
            return f"[{', '.join(map(toml_repr, value))}]"
        case FrozenOrderedDict():
            entries = (
                f"{key!r}: {toml_repr(item)}" for key, item in value.items()
            )
            return f"{{{', '.join(entries)}}}"
        case _:
            return repr(value)


def toml_text(value: FrozenTomlValue) -> str:
    match value:
        case bool():
            return str(value).lower()
        case FrozenList() | FrozenOrderedDict():
            return toml_repr(value)
        case _:
            return str(value)


def clippy_lines(config: ClippyConfig) -> Iterator[str]:
    yield from (
        f"`{name}` is `{toml_text(value)}`."
        for name, value in config.settings.items()
    )
    for bans in (
        config.disallowed_types,
        config.disallowed_methods,
        config.disallowed_macros,
    ):
        yield from ban_lines(bans)


def lints_of(fragment: str) -> Lints:
    match decode_manifest(fragment):
        case Ok(manifest) if manifest.lints is not None:
            return manifest.lints.clippy
        case _:
            return NO_LINTS.clippy


def settings_of(clippy: str) -> Iterator[str]:
    match decode_clippy(clippy):
        case Ok(config):
            yield from clippy_lines(config)
        case _:
            return


def profile(fragment: str, *, clippy: str) -> Profile:
    lints = lints_of(fragment)
    return Profile(
        tool=Linter.CLIPPY,
        summary=FrozenList((
            *(
                line
                for level in LEVELS
                for line in level_lines(lints, level=level)
            ),
            *settings_of(clippy),
        )),
    )


def text_of(path: Path) -> str:
    return path.read_bytes().decode() if path.is_file() else ""


def teaching(
    standards: str,
    *,
    configs: Iterable[str],
    core_configs: Iterable[str],
    fragment: str,
    clippy: str,
) -> Teaching:
    lints = Path(standards, fragment)
    settings = Path(standards, clippy)
    return Teaching(
        configs=FrozenList(
            Path(standards, config).as_posix() for config in configs
        ),
        core_configs=FrozenList(
            Path(standards, config).as_posix() for config in core_configs
        ),
        profiles=FrozenList((
            profile(text_of(lints), clippy=text_of(settings)),
        )),
        sources=FrozenList((lints.as_posix(), settings.as_posix())),
    )
