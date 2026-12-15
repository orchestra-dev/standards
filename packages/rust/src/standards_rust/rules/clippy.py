from enum import Enum
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import tomli_w
from checks.base.schema import Schema
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.schema import FrozenTomlValue
lazy from checks.base.collections import ReadableSequence

from standards_rust.rules.rust_paths import RustPath, rust_path

POINTERS: Final = FrozenList(
    map(
        rust_path,
        (
            "alloc::boxed::Box",
            "alloc::rc::Rc",
            "alloc::rc::Weak",
            "alloc::sync::Arc",
            "alloc::sync::Weak",
        ),
    ),
)
KEEP_PLAIN: Final = (
    "keep a recursive type's parts in a `Vec` and refer to them by index"
)
PLAIN: Final = f"the core holds plain values; fix: {KEEP_PLAIN}"
BAN_KEYS: Final = FrozenList((
    "disallowed-types",
    "disallowed-methods",
    "disallowed-macros",
))


@final
@record
class ClippyBan:
    path: RustPath
    options: FrozenOrderedDict[str, FrozenTomlValue]

    def setting(self) -> FrozenOrderedDict[str, FrozenTomlValue] | str:
        return (
            FrozenOrderedDict.of({"path": str(self.path), **self.options})
            if self.options
            else str(self.path)
        )


@final
@record
class ClippyConfig:
    disallowed_types: FrozenList[ClippyBan]
    disallowed_methods: FrozenList[ClippyBan]
    disallowed_macros: FrozenList[ClippyBan]
    settings: FrozenOrderedDict[str, FrozenTomlValue]


CLIPPY: Final[Schema[ClippyConfig]] = Schema(name="ClippyConfig")


def merged_bans(
    base: Iterable[ClippyBan],
    *,
    standard: ReadableSequence[ClippyBan],
) -> FrozenList[ClippyBan]:
    paths = FrozenList(item.path for item in standard)
    return FrozenList((
        *standard,
        *(item for item in base if item.path not in paths),
    ))


def ban_settings(
    bans: Iterable[ClippyBan],
) -> Iterator[FrozenOrderedDict[str, FrozenTomlValue] | str]:
    return map(ClippyBan.setting, bans)


class ClippyScope(Enum):
    CORE = "core"
    LINT = "lint"


def rendered(
    base: ClippyConfig, *, standard: ClippyConfig, scope: ClippyScope
) -> str:
    types = merged_bans(
        base.disallowed_types,
        standard=standard.disallowed_types,
    )
    known = FrozenList(item.path for item in types)
    pointers = FrozenList(
        ClippyBan(path=pointer, options=FrozenOrderedDict.of({"reason": PLAIN}))
        for pointer in POINTERS
        if scope is ClippyScope.CORE and pointer not in known
    )
    methods = merged_bans(
        base.disallowed_methods, standard=standard.disallowed_methods
    )
    macros = merged_bans(
        base.disallowed_macros, standard=standard.disallowed_macros
    )
    merged = FrozenOrderedDict.of({
        **base.settings,
        **standard.settings,
        "disallowed-types": tuple(ban_settings((*types, *pointers))),
        "disallowed-methods": tuple(ban_settings(methods)),
        "disallowed-macros": tuple(ban_settings(macros)),
    })
    return tomli_w.dumps(merged)
