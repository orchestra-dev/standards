from datetime import date

import pytest
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from standards_rust.languages.payloads import decode_clippy
from standards_rust.rules.clippy import (
    PLAIN,
    POINTERS,
    ClippyBan,
    ClippyScope,
    rendered,
)
from standards_rust.rules.rust_paths import rust_path
from tests.texts import clippy_config


def merged(base: str, standard: str, *, scope: ClippyScope) -> str:
    return rendered(
        clippy_config(base),
        standard=clippy_config(standard),
        scope=scope,
    )


def test_clippy_settings_keep_quoted_and_native_toml_dates_distinct() -> None:
    quoted = clippy_config('[custom]\nrelease = "2026-11-30"')
    native = clippy_config("[custom]\nrelease = 2026-11-30")
    assert quoted.settings.get("custom") == FrozenOrderedDict.of({
        "release": "2026-11-30",
    })
    assert native.settings.get("custom") == FrozenOrderedDict.of({
        "release": date(2026, 11, 30),
    })


def test_the_core_config_adds_the_pointers_to_the_base() -> None:
    base = 'msrv = "1.90"\ndisallowed-types = ["core::cell::Cell", "alloc::boxed::Box", { path = "alloc::rc::Rc", reason = "mine" }]\n'
    config = clippy_config(merged(base, "", scope=ClippyScope.CORE))
    assert config.settings.get("msrv") == "1.90"
    assert [ban.setting() for ban in config.disallowed_types] == [
        "core::cell::Cell",
        "alloc::boxed::Box",
        FrozenOrderedDict.of({"path": "alloc::rc::Rc", "reason": "mine"}),
        *(
            FrozenOrderedDict.of({"path": str(pointer), "reason": PLAIN})
            for pointer in POINTERS
            if str(pointer) not in {"alloc::rc::Rc", "alloc::boxed::Box"}
        ),
    ]
    fresh = clippy_config(merged("", "", scope=ClippyScope.CORE))
    assert [ban.setting() for ban in fresh.disallowed_types] == [
        FrozenOrderedDict.of({"path": str(pointer), "reason": PLAIN})
        for pointer in POINTERS
    ]


def test_workspace_clippy_keeps_the_standard_bans_alongside_project_settings() -> (
    None
):
    written = merged(
        (
            'msrv = "1.90"\n'
            'disallowed-types = ["project::Record", "serde_json::Value"]\n'
            "[custom]\n\u0022date ü\u0022 = 2026-11-30\nvalues = [{ threshold = 2 }]\n"
        ),
        (
            'disallowed-types = [{ path = "serde_json::Value", reason = "typed payloads" }]\n'
            'disallowed-macros = ["serde_json::json"]\n'
            'disallowed-methods = ["serde_json::to_value"]\n'
        ),
        scope=ClippyScope.LINT,
    )
    config = clippy_config(written)
    assert hash(config.settings) == hash(clippy_config(written).settings)
    assert config.settings == FrozenOrderedDict.of({
        "msrv": "1.90",
        "custom": FrozenOrderedDict.of({
            "date ü": date(2026, 11, 30),
            "values": FrozenList((FrozenOrderedDict.of({"threshold": 2}),)),
        }),
    })
    assert [ban.setting() for ban in config.disallowed_types] == [
        FrozenOrderedDict.of({
            "path": "serde_json::Value",
            "reason": "typed payloads",
        }),
        "project::Record",
    ]
    assert [ban.path for ban in config.disallowed_macros] == [
        rust_path("serde_json::json"),
    ]
    assert [ban.path for ban in config.disallowed_methods] == [
        rust_path("serde_json::to_value"),
    ]


def test_the_standard_settings_win_over_the_project_settings() -> None:
    config = clippy_config(
        merged(
            'too-many-arguments-threshold = 9\nmsrv = "1.90"\n',
            "too-many-arguments-threshold = 4\n",
            scope=ClippyScope.LINT,
        ),
    )
    assert config.settings == FrozenOrderedDict.of({
        "too-many-arguments-threshold": 4,
        "msrv": "1.90",
    })


@pytest.mark.parametrize(
    "setting",
    FrozenList(('"serde_json::Value"', '[{ reason = "typed payloads" }]')),
)
def test_clippy_rejects_malformed_standard_bans(setting: str) -> None:
    found = decode_clippy(f"disallowed-types = {setting}")
    assert isinstance(found, Err)
    assert "disallowed-types" in found.error.message


def test_a_ban_without_options_keeps_none() -> None:
    config = clippy_config('disallowed-types = ["a::B", { path = "c::D" }]')
    assert config.disallowed_types == (
        ClippyBan(path=rust_path("a::B"), options=FrozenOrderedDict()),
        ClippyBan(path=rust_path("c::D"), options=FrozenOrderedDict()),
    )
    assert [ban.setting() for ban in config.disallowed_types] == [
        "a::B",
        "c::D",
    ]
