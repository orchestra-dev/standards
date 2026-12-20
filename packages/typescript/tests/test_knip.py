from json import dumps
from pathlib import PurePosixPath
from re import search
from typing import Final
lazy from collections.abc import Iterable

from checks.base.schema import EMPTY_MAPPING, JSON_TABLE, Records, Wanted
from checks.base.values import Finding, Outcome
from standards_testkit.helpers import as_json, decode_json, entry, excepted, ok
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.result import Err, Ok
from std.schema import Malformed

from standards_typescript.rules import knip
from standards_typescript.rules.config import ConfigPurpose
from standards_typescript.rules.config_data import json_table
from standards_typescript.rules.knip import KnipFields, KnipHint
from tests.texts import knip_run, refusal

WRITTEN: Final = PurePosixPath("node_modules/.cache/standards/knip.json")
WRITTEN_TESTS: Final = PurePosixPath(
    "node_modules/.cache/standards/knip-tests.json"
)
TESTS: Final = (
    "**/test/**",
    "**/tests/**",
    "**/__tests__/**",
    "**/*.test.*",
    "**/*.spec.*",
)


def written(
    run_name: knip.KnipMode,
    path: PurePosixPath,
    texts: OrderedMapping[str, str],
) -> OrderedMapping[str, JsonValue]:
    result = knip_run(knip.KnipSetup(mode=run_name), texts, excepted(texts))
    outcome = ok(
        result,
    )
    assert outcome.lines == (path.as_posix(),)
    contents = outcome.writes.get(path.as_posix(), "")
    return decode_json(
        contents,
        schema=FrozenOrderedDict[str, JsonValue],
    )


def production(
    texts: OrderedMapping[str, str],
) -> OrderedMapping[str, JsonValue]:
    return written("production", WRITTEN, texts)


def production_refusal(texts: OrderedMapping[str, str]) -> str:
    result = knip_run(knip.KnipSetup(mode="production"), texts, excepted(texts))
    return refusal(
        result,
    )


def test_knip_config_reads_the_knip_config_and_the_manifest() -> None:
    assert (
        PurePosixPath("knip.json"),
        PurePosixPath("knip.jsonc"),
        PurePosixPath("package.json"),
    ) == knip.FILES


def test_the_test_files_leave_production_as_ignored_files() -> None:
    assert production(FrozenOrderedDict()).get("ignoreFiles") == [*TESTS]


def test_production_reports_the_unused_exports_of_entry_files() -> None:
    assert production(FrozenOrderedDict()).get("includeEntryExports") is True


def test_the_project_s_config_stays_with_the_test_files_after_its_own() -> None:
    config = FrozenOrderedDict.of({
        "$schema": "s",
        "ignoreFiles": FrozenList(("scripts/**",)),
    })
    assert production(
        FrozenOrderedDict.of({"knip.jsonc": dumps(config, default=dict)}),
    ) == FrozenOrderedDict.of({
        **config,
        "ignore": [],
        "workspaces": FrozenOrderedDict.of({
            ".": FrozenOrderedDict.of({"entry": []}),
        }),
        "includeEntryExports": True,
        "ignoreFiles": ["scripts/**", *TESTS],
    })


def test_an_unused_exception_s_path_is_ignored_in_production() -> None:
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(
            FrozenOrderedDict.of({"ignore": FrozenList(("dist/**",))}),
            default=dict,
        ),
        "exceptions.toml": entry("src/generated/**", rule="unused")
        + entry("src/a.ts", rule="lint/eslint/no-bitwise")
        + entry("pkg/a.py", rule="unused")
        + 'names = ["A.b"]\n',
    })
    assert production(texts) == FrozenOrderedDict.of({
        "ignore": ["dist/**", "src/generated/**"],
        "workspaces": FrozenOrderedDict.of({
            ".": FrozenOrderedDict.of({"entry": []}),
        }),
        "includeEntryExports": True,
        "ignoreFiles": [*TESTS],
    })


def test_production_enters_each_workspace_only_through_its_declared_files() -> (
    None
):
    config = FrozenOrderedDict.of({
        "entry": FrozenList(("bin.ts!",)),
        "workspaces": FrozenOrderedDict.of({
            ".": FrozenOrderedDict.of({"entry": "tool.ts!"}),
            "packages/core": FrozenOrderedDict.of({
                "entry": FrozenList(("src/cli.ts!",)),
            }),
            "tools/*": EMPTY_MAPPING,
        }),
    })
    manifest = FrozenOrderedDict.of({
        "workspaces": FrozenList(("./packages/*", "apps/*", "!apps/old")),
    })
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(config, default=dict),
        "package.json": dumps(manifest, default=dict),
    })
    assert production(texts).get("workspaces") == FrozenOrderedDict.of({
        "packages/*": FrozenOrderedDict.of({"entry": []}),
        "apps/*": FrozenOrderedDict.of({"entry": []}),
        "packages/core": FrozenOrderedDict.of({"entry": ["src/cli.ts!"]}),
        "tools/*": FrozenOrderedDict.of({"entry": []}),
        ".": FrozenOrderedDict.of({"entry": ["bin.ts!", "tool.ts!"]}),
    })
    assert "entry" not in production(texts)


def test_production_reads_the_workspaces_of_a_manifest_s_packages() -> None:
    manifest = FrozenOrderedDict.of({
        "workspaces": FrozenOrderedDict.of({
            "packages": FrozenList(("packages/*",)),
        }),
    })
    assert production(
        FrozenOrderedDict.of({"package.json": dumps(manifest, default=dict)}),
    ).get("workspaces") == FrozenOrderedDict.of({
        "packages/*": FrozenOrderedDict.of({"entry": []}),
        ".": FrozenOrderedDict.of({"entry": []}),
    })


def test_the_tests_run_ignores_the_exceptions_and_keeps_the_test_files() -> (
    None
):
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(
            FrozenOrderedDict.of({"entry": FrozenList(("src/cli.ts",))}),
            default=dict,
        ),
        "exceptions.toml": entry("test/fixtures/**", rule="unused"),
    })
    assert written("tests", WRITTEN_TESTS, texts) == FrozenOrderedDict.of({
        "entry": ["src/cli.ts"],
        "ignore": ["test/fixtures/**"],
    })


def listed(path: PurePosixPath, **lists: str) -> str:
    return entry(path.as_posix(), rule="unused") + "".join(
        f"{key} = {names}\n" for key, names in lists.items()
    )


def ignoring(
    binaries: Iterable[str],
    dependencies: Iterable[str] = (),
) -> OrderedMapping[str, JsonValue]:
    return as_json(
        FrozenOrderedDict.of({
            "ignoreBinaries": FrozenList(binaries),
            "ignoreDependencies": FrozenList(dependencies),
        }),
    )


def test_a_name_on_the_root_package_json_is_ignored_at_the_root() -> None:
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(
            FrozenOrderedDict.of({"entry": FrozenList(("src/cli.ts!",))}),
            default=dict,
        ),
        "exceptions.toml": listed(
            PurePosixPath("package.json"), binaries='["wasm-pack"]'
        ),
    })
    assert production(texts).get("workspaces") == FrozenOrderedDict.of({
        ".": FrozenOrderedDict.of({
            "entry": ["src/cli.ts!"],
            **ignoring(("wasm-pack",)),
        }),
    })
    assert written("tests", WRITTEN_TESTS, texts) == FrozenOrderedDict.of({
        "ignore": [],
        "workspaces": FrozenOrderedDict.of({
            ".": FrozenOrderedDict.of({
                "entry": ["src/cli.ts!"],
                **ignoring(("wasm-pack",)),
            }),
        }),
    })


def test_a_name_on_a_workspace_s_package_json_keeps_its_entries() -> None:
    config = as_json(
        FrozenOrderedDict.of({
            "workspaces": FrozenOrderedDict.of({
                "packages/*": FrozenOrderedDict.of({
                    "entry": FrozenList(("src/main.ts!",)),
                }),
            }),
        }),
    )
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(config, default=dict),
        "package.json": dumps(
            FrozenOrderedDict.of({"workspaces": FrozenList(("packages/*",))}),
            default=dict,
        ),
        "exceptions.toml": listed(
            PurePosixPath("packages/web/package.json"),
            binaries='["wasm-pack"]',
        )
        + listed(
            PurePosixPath("packages/web/package.json"),
            binaries='["cargo"]',
            dependencies='["wasm-pack"]',
        ),
    })
    ignored = as_json(
        FrozenOrderedDict.of({
            "entry": FrozenList(("src/main.ts!",)),
            **ignoring(("wasm-pack", "cargo"), ("wasm-pack",)),
        }),
    )
    assert production(texts).get("workspaces") == FrozenOrderedDict.of({
        "packages/*": FrozenOrderedDict.of({"entry": ["src/main.ts!"]}),
        ".": FrozenOrderedDict.of({"entry": []}),
        "packages/web": ignored,
    })
    assert written("tests", WRITTEN_TESTS, texts).get(
        "workspaces",
    ) == FrozenOrderedDict.of({
        **json_table(config.get("workspaces")),
        "packages/web": ignored,
    })


def hint(name: str, workspace: str | None, key: str) -> knip.KnipHint:
    if workspace is None:
        return KnipHint(type=key, identifier=name)
    return KnipHint(type=key, identifier=name, workspace=workspace)


HINTS: Final = (
    hint("[src/main.ts]", None, "entry-top-level"),
    hint("cargo", "packages/web", "ignoreDependencies"),
    hint("wasm-pack", "packages/web", "ignoreDependencies"),
    hint("pnpm", ".", "ignoreDependencies"),
    hint("cargo", "packages/web", "ignoreBinaries"),
    hint("pnpm", None, "ignoreBinaries"),
)


def test_a_name_knip_finds_no_use_for_is_stale_in_its_list() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": listed(
            PurePosixPath("packages/web/package.json"),
            binaries='["cargo"]',
            dependencies='["wasm-pack"]',
        )
        + listed(PurePosixPath("package.json"), binaries='["pnpm"]'),
    })
    checked = knip.stale(Ok(HINTS), exceptions=excepted(texts))
    outcome = ok(checked)
    assert outcome.lines == (
        (
            "exceptions.toml (packages/web/package.json): unused name `cargo`"
            " matches no finding; fix: remove it from `dependencies`"
        ),
        (
            "exceptions.toml (packages/web/package.json): unused name"
            " `wasm-pack` matches no finding; fix: remove it from"
            " `dependencies`"
        ),
        (
            "exceptions.toml (package.json): unused name `pnpm` matches no"
            " finding; fix: remove it from `dependencies`"
        ),
        (
            "exceptions.toml (packages/web/package.json): unused name `cargo`"
            " matches no finding; fix: remove it from `binaries`"
        ),
        (
            "exceptions.toml (package.json): unused name `pnpm` matches no"
            " finding; fix: remove it from `binaries`"
        ),
        "Found 5 issues",
    )
    assert outcome.status == 1
    *_, last = outcome.findings
    assert last == Finding(
        rule="stale-exception",
        message=(
            "(package.json) unused name `pnpm` matches no finding; fix:"
            " remove it from `binaries`"
        ),
        path=PurePosixPath("exceptions.toml"),
    )
    remaining = knip.stale(Ok(HINTS[:1]), exceptions=excepted(texts))
    assert ok(remaining) == Outcome()


def test_knip_reports_the_invalid_field_from_its_config() -> None:
    message = production_refusal(
        FrozenOrderedDict.of({"knip.json": '{"entry":false}'})
    )
    assert search(
        r"knip.json: Invalid JSON.*entry",
        message,
    )


def test_a_commented_knip_jsonc_is_read_and_a_commented_knip_json_refused() -> (
    None
):
    commented = '// kept\n{"ignore": ["gen/**"]}'
    assert production(FrozenOrderedDict.of({"knip.jsonc": commented})).get(
        "ignore",
    ) == ["gen/**"]
    assert production_refusal(
        FrozenOrderedDict.of({"knip.json": commented}),
    ).startswith("knip.json: ")


def test_the_config_s_fields_are_wanted_only_once_its_table_is_read() -> None:
    table = Wanted(schema=JSON_TABLE, text="{}")
    assert (
        knip.config_wanted(FrozenOrderedDict(), records=FrozenOrderedDict())
        == ()
    )
    assert knip.config_wanted(
        FrozenOrderedDict.of({PurePosixPath("knip.json"): "{}"}),
        records=FrozenOrderedDict(),
    ) == (table,)
    malformed: Records = FrozenOrderedDict.of({
        table: Err(Malformed(message="bad")),
    })
    assert knip.config_wanted(
        FrozenOrderedDict.of({PurePosixPath("knip.json"): "{}"}),
        records=malformed,
    ) == (table,)
    assert knip.config_wanted(
        FrozenOrderedDict.of({PurePosixPath("knip.json"): "{}"}),
        records=FrozenOrderedDict.of({table: Ok(EMPTY_MAPPING)}),
    ) == (table, Wanted(schema=knip.KNIP_FIELDS, text="{}"))
    assert knip.config_wanted(
        FrozenOrderedDict.of({PurePosixPath("knip.jsonc"): "{} // empty"}),
        records=FrozenOrderedDict(),
    ) == (Wanted(schema=JSON_TABLE, text="{}         "),)


def test_a_project_without_a_knip_config_has_an_empty_knip_json() -> None:
    read = knip.config_of(FrozenOrderedDict(), records=FrozenOrderedDict())
    config = ok(read)
    assert config == knip.Config(
        path=PurePosixPath("knip.json"),
        table=FrozenOrderedDict(),
        fields=KnipFields(),
    )


def test_the_refusals_name_each_pattern_that_hides_files() -> None:
    config: OrderedMapping[str, JsonValue] = FrozenOrderedDict.of({
        "$schema": "s",
        "entry": FrozenList(("./src/cli.ts!", "src/gone.ts!", 3, "src/*.ts!")),
        "ignore": "gen/**",
        "workspaces": FrozenOrderedDict.of({
            "web": FrozenOrderedDict.of({"entry": "!main.ts"}),
            "api": "x",
        }),
    })
    assert knip.refusals(config, files=FrozenList(("src/cli.ts",))) == (
        knip.Refusal(
            where="entry",
            pattern="src/gone.ts!",
            problem="names the unlisted file",
            fix="name a file git lists, or remove it",
        ),
        knip.Refusal(
            where="entry",
            pattern="3",
            problem="lacks `!` on",
            fix="end it in `!`",
        ),
        knip.Refusal(
            where="entry",
            pattern="src/*.ts!",
            problem="has the wildcard",
            fix="remove it",
        ),
        knip.Refusal(
            where="ignore",
            pattern="gen/**",
            problem="sets",
            fix="remove it",
        ),
        knip.Refusal(
            where="workspaces.web.entry",
            pattern="!main.ts",
            problem="negates",
            fix="remove it",
        ),
    )


def test_a_name_s_workspace_takes_the_entries_of_its_deepest_pattern() -> None:
    config = as_json(
        FrozenOrderedDict.of({
            "workspaces": FrozenOrderedDict.of({
                "**/packages/*": FrozenOrderedDict.of({
                    "entry": FrozenList(("deep.ts!",)),
                }),
                "packages/*": FrozenOrderedDict.of({
                    "entry": FrozenList(("shallow.ts!",)),
                }),
            }),
        }),
    )
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(config, default=dict),
        "exceptions.toml": listed(
            PurePosixPath("packages/web/package.json"),
            dependencies='["cargo"]',
        )
        + listed(
            PurePosixPath("apps/site/package.json"), dependencies='["pnpm"]'
        ),
    })
    assert written("tests", WRITTEN_TESTS, texts).get(
        "workspaces",
    ) == FrozenOrderedDict.of({
        **json_table(config.get("workspaces")),
        "packages/web": FrozenOrderedDict.of({
            "entry": ["deep.ts!"],
            **ignoring((), ("cargo",)),
        }),
        "apps/site": ignoring((), ("pnpm",)),
    })


def test_a_manifest_s_workspaces_without_packages_list_no_workspace() -> None:
    manifest = FrozenOrderedDict.of({
        "workspaces": FrozenOrderedDict.of({"nohoist": FrozenList(("**/a",))}),
    })
    assert production(
        FrozenOrderedDict.of({"package.json": dumps(manifest, default=dict)}),
    ).get("workspaces") == FrozenOrderedDict.of({
        ".": FrozenOrderedDict.of({"entry": []}),
    })


def test_the_fallback_stryker_config_is_set_where_knip_reads_it() -> None:
    path = PurePosixPath("node_modules/.cache/standards/stryker.config.json")
    setup = knip.KnipSetup(mode="tests", fallbacks=FrozenList((path,)))
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(
            FrozenOrderedDict.of({"entry": FrozenList(("a.ts!",))}),
            default=dict,
        ),
    })
    result = knip_run(setup, texts, excepted(texts))
    outcome = ok(result)
    contents = outcome.writes.get(WRITTEN_TESTS.as_posix(), "")
    assert decode_json(
        contents,
        schema=dict[str, JsonValue],
    ) == FrozenOrderedDict.of({
        "entry": ["a.ts!"],
        "ignore": [],
        "stryker": FrozenOrderedDict.of({"config": [path.as_posix()]}),
    })


def test_an_audit_writes_the_config_without_the_exceptions() -> None:
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(
            FrozenOrderedDict.of({"ignore": FrozenList(("dist/**",))}),
            default=dict,
        ),
        "exceptions.toml": entry("src/generated/**", rule="unused")
        + listed(PurePosixPath("package.json"), binaries='["pnpm"]'),
    })
    path = PurePosixPath("node_modules/.cache/standards/knip-tests-audit.json")
    result = knip_run(
        knip.KnipSetup(mode="tests", purpose=ConfigPurpose.AUDIT),
        texts,
        excepted(texts),
    )
    outcome = ok(
        result,
    )
    assert outcome.lines == (path.as_posix(),)
    contents = outcome.writes.get(path.as_posix(), "")
    assert decode_json(
        contents,
        schema=dict[str, JsonValue],
    ) == FrozenOrderedDict.of({"ignore": ["dist/**"]})


def test_a_name_knip_ignores_outside_the_exceptions_names_its_workspace() -> (
    None
):
    hints = FrozenList(hint("pnpm", "apps/site", key) for key in knip.IGNORED)
    exceptions = excepted(FrozenOrderedDict())
    reported = Ok(hints)
    outcome = ok(knip.stale(reported, exceptions=exceptions))
    assert outcome.lines == (
        (
            "exceptions.toml (apps/site): unused name `pnpm` matches no"
            " finding; fix: remove it from `binaries`"
        ),
        (
            "exceptions.toml (apps/site): unused name `pnpm` matches no"
            " finding; fix: remove it from `dependencies`"
        ),
        "Found 2 issues",
    )


def test_a_workspace_s_entries_are_read_under_its_folder() -> None:
    config: OrderedMapping[str, JsonValue] = FrozenOrderedDict.of({
        "ignoreFiles": 3,
        "workspaces": FrozenOrderedDict.of({
            "packages/web": FrozenOrderedDict.of({
                "entry": FrozenList(("src/main.ts!", "src/gone.ts!")),
            }),
        }),
    })
    assert knip.refusals(
        config, files=FrozenList(("packages/web/src/main.ts",))
    ) == (
        knip.Refusal(
            where="ignoreFiles",
            pattern="3",
            problem="sets",
            fix="remove it",
        ),
        knip.Refusal(
            where="workspaces.packages/web.entry",
            pattern="src/gone.ts!",
            problem="names the unlisted file",
            fix="name a file git lists, or remove it",
        ),
    )
