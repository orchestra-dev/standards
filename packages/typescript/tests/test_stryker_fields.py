from json import dumps
from pathlib import PurePosixPath
from re import search

from standards_testkit.helpers import ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Result
from std.schema import Malformed

from standards_typescript.languages import payloads
from standards_typescript.rules import tool_config
from standards_typescript.rules.tool_config import StrykerConfig, StrykerFields


def stryker_config_of(
    text: str | None,
    *,
    path: PurePosixPath = tool_config.STRYKER_SETTINGS,
) -> Result[StrykerConfig, Malformed]:
    return tool_config.stryker_config_of(
        payloads.decode_stryker(text) if text is not None else None,
        path=path,
    )


def test_a_stryker_config_rejects_non_string_globs() -> None:
    payload = dumps(
        FrozenOrderedDict.of({"mutate": FrozenList(("src/**", 3))}),
        default=dict,
    )
    result = stryker_config_of(
        payload,
        path=PurePosixPath("stryker.json"),
    )
    assert isinstance(result, Err)
    assert search(r"^stryker\.json: .*mutate", result.error.message)


def test_a_missing_stryker_config_reads_as_empty() -> None:
    assert ok(stryker_config_of(None)) == StrykerConfig(
        fields=StrykerFields(),
        mutate=FrozenList(),
        vitest=FrozenOrderedDict(),
    )


def test_a_stryker_config_reads_its_globs_and_vitest() -> None:
    text = dumps(
        FrozenOrderedDict.of({
            "mutate": FrozenList(("src/**",)),
            "vitest": FrozenOrderedDict.of({"configFile": "v.ts"}),
        }),
        default=dict,
    )
    config = ok(stryker_config_of(text))
    assert config == StrykerConfig(
        fields=ok(payloads.decode_stryker(text)),
        mutate=FrozenList(("src/**",)),
        vitest=FrozenOrderedDict.of({"configFile": "v.ts"}),
    )


def test_a_malformed_stryker_config_is_named_by_its_default_path() -> None:
    result = tool_config.stryker_config_of(Err(Malformed(message="bad")))
    assert isinstance(result, Err)
    assert result.error.message.startswith("stryker.config.json: ")
