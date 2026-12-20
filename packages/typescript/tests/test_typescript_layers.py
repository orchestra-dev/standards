from json import dumps
from pathlib import PurePosixPath
from typing import Annotated, Final, TypedDict
lazy from collections.abc import Iterable, Iterator

from checks.base.globs import Glob, declared_globs, parse_glob
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome
from pydantic import BeforeValidator
from standards_testkit.helpers import (
    decode_json,
    entry,
    excepted,
    manifests,
    ok,
)
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from standards_typescript.languages.typescript import oxlint_templates
from standards_typescript.rules import layering
from standards_typescript.rules.tool_config import (
    OXLINT_IMPORTS,
    OxlintSetup,
    oxlint_config,
    oxlint_paths,
)
from tests.texts import layers_of, oxlint_read, refusal
from tests.web_fixtures import web_fixture

USE: Final = 'use "core", "shell" or "ui"'


def laid_out(
    files: Iterable[str],
    texts: OrderedMapping[str, str],
    *,
    listing_kind: layering.LayerListing = layering.LayerListing.ALL,
) -> Outcome:
    return ok(layers_of(files, texts, listing_kind=listing_kind))


def manifest(layer: object = None) -> str:
    declared = (
        FrozenOrderedDict.of({
            "standards": FrozenOrderedDict.of({"layer": layer})
        })
        if layer is not None
        else EMPTY_MAPPING
    )
    return dumps(FrozenOrderedDict.of({"name": "p", **declared}), default=dict)


def test_layers_read_the_manifest_of_every_folder_above_a_file() -> None:
    files = FrozenList(
        map(
            PurePosixPath,
            (
                "packages/a/src/x.ts",
                "packages/a/b.ts",
                "y.ts",
            ),
        )
    )
    expected = FrozenList(
        map(
            PurePosixPath,
            (
                "packages/a/src/package.json",
                "packages/a/package.json",
                "packages/package.json",
                "package.json",
            ),
        )
    )
    assert FrozenList(layering.manifests(files)) == expected


def test_each_file_takes_the_layer_of_its_nearest_package() -> None:
    texts = FrozenOrderedDict.of({
        "package.json": manifest(),
        "packages/io/package.json": manifest("shell"),
        "packages/io/plugins/pure/package.json": manifest("core"),
        "packages/app/package.json": manifest("ui"),
        "packages/model/package.json": manifest(),
    })
    outcome = laid_out(
        (
            "scripts/build.ts",
            "packages/io/src/core/read.ts",
            "packages/io/plugins/pure/src/a.ts",
            "packages/io/plugins/b.ts",
            "packages/app/src/main.tsx",
            "packages/model/lib/deep/x.ts",
        ),
        texts,
    )
    (document,) = outcome.lines
    assert outcome.status == 0
    assert decode_json(document, schema=list[dict[str, str]]) == [
        FrozenOrderedDict.of({
            "layer": "core",
            "folder": ".",
            "path": "scripts/build.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "shell",
            "folder": "packages/io",
            "path": "packages/io/src/core/read.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "core",
            "folder": "packages/io/plugins/pure",
            "path": "packages/io/plugins/pure/src/a.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "shell",
            "folder": "packages/io",
            "path": "packages/io/plugins/b.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "ui",
            "folder": "packages/app",
            "path": "packages/app/src/main.tsx",
        }),
        FrozenOrderedDict.of({
            "layer": "core",
            "folder": "packages/model",
            "path": "packages/model/lib/deep/x.ts",
        }),
    ]


def test_a_file_outside_any_package_is_core() -> None:
    assert laid_out(("a.ts",), FrozenOrderedDict()) == Outcome(
        lines=FrozenList((
            '[{"layer": "core", "folder": ".", "path": "a.ts"}]',
        )),
    )


def test_an_unknown_layer_fails_naming_its_manifest() -> None:
    texts = FrozenOrderedDict.of({
        "a/package.json": manifest("Shell"),
        "b/package.json": manifest(FrozenList(("ui",))),
        "c/package.json": manifest("shell"),
    })
    outcome = laid_out(("a/x.ts", "a/y.ts", "b/x.ts", "c/x.ts"), texts)
    assert outcome == Outcome(
        lines=FrozenList((
            f'a/package.json: standards.layer is "Shell"; {USE}',
            f'b/package.json: standards.layer is ["ui"]; {USE}',
        )),
        status=1,
    )


def named(name: str, layer: object = None) -> str:
    declared = (
        FrozenOrderedDict.of({
            "standards": FrozenOrderedDict.of({"layer": layer})
        })
        if layer is not None
        else EMPTY_MAPPING
    )
    return dumps(FrozenOrderedDict.of({"name": name, **declared}), default=dict)


class ImportPath(TypedDict, total=False, extra_items=JsonValue):
    name: str
    allowImportNames: FrozenList[str]
    importNames: FrozenList[str]
    message: str


TYPE_IMPORTS: Final = '"allowTypeImports": true'


class ImportPattern(TypedDict, extra_items=JsonValue):
    group: FrozenList[str]
    message: str


class Restriction(TypedDict, total=False, extra_items=JsonValue):
    paths: FrozenList[ImportPath]
    patterns: FrozenList[ImportPattern]


ImportRules: Final = TypedDict(
    "ImportRules",
    {"no-restricted-imports": tuple[str, Restriction]},
)


type ConfigGlob = Annotated[Glob, BeforeValidator(parse_glob)]


class ImportOverride(TypedDict, extra_items=JsonValue):
    files: FrozenList[ConfigGlob]
    excludeFiles: FrozenList[ConfigGlob]
    rules: ImportRules


class UiOverride(TypedDict, extra_items=JsonValue):
    files: FrozenList[ConfigGlob]
    excludeFiles: FrozenList[ConfigGlob]
    rules: FrozenOrderedDict[str, FrozenList[JsonValue]]


def configured(texts: OrderedMapping[str, str], *files: str) -> Outcome:
    setup = OxlintSetup(
        config="/std/oxlint.config.ts",
        cwd="/work",
        files=FrozenList(map(PurePosixPath, files)),
    )
    result = oxlint_config(
        setup,
        read=oxlint_read(texts),
        templates=oxlint_templates(),
        exceptions=excepted(texts),
    )
    return ok(
        result,
    )


def overrides(
    texts: OrderedMapping[str, str],
    *files: str,
) -> Iterator[ImportOverride]:
    outcome = configured(texts, *files)
    config = outcome.writes.get(OXLINT_IMPORTS, "")
    return (
        decode_json(line.strip().removesuffix(","), schema=ImportOverride)
        for line in config.splitlines()
        if '"no-restricted-imports"' in line
    )


def restriction(override: ImportOverride) -> Restriction:
    rules = override.get("rules")
    level, options = rules.get("no-restricted-imports")
    assert level == "error"
    return options


def group(override: ImportOverride) -> FrozenList[str]:
    patterns = restriction(override).get("patterns")
    assert patterns is not None
    (pattern,) = patterns
    return FrozenList(pattern.get("group"))


def scope(
    override: ImportOverride | UiOverride,
) -> tuple[FrozenList[str], FrozenList[str]]:
    files = override.get("files")
    excluded = override.get("excludeFiles")
    return FrozenList(map(str, files)), FrozenList(map(str, excluded))


TOOLING: Final = (
    "**/*.test.{ts,tsx}",
    "**/test/**",
    "**/*.config.{ts,tsx,mts,js,mjs}",
    "**/vitest.fast-check.projects.ts",
    "**/vitest.fast-check.setup.ts",
    "**/vitest.setup.ts",
)
NESTED: Final = FrozenOrderedDict.of({
    "package.json": named("root"),
    "packages/io/package.json": named("@w/io", "shell"),
    "packages/io/pure/package.json": named("@w/pure"),
    "packages/app/package.json": named("@w/app", "ui"),
})
NESTED_FILES: Final = (
    "x.ts",
    "packages/io/a.ts",
    "packages/io/pure/b.ts",
    "packages/app/c.tsx",
)


def test_oxlint_config_reads_the_sources_and_their_manifests() -> None:
    setup = OxlintSetup(
        config="/std/oxlint.config.ts",
        cwd="/work",
        files=FrozenList((PurePosixPath("p/x.ts"),)),
    )
    assert oxlint_paths(setup) == FrozenList(
        map(PurePosixPath, ("p/package.json", "package.json", "p/x.ts"))
    )


def test_each_package_restricts_imports_in_its_files_alone() -> None:
    configured_imports = overrides(NESTED, *NESTED_FILES)
    scopes = FrozenList(map(scope, configured_imports))
    assert scopes == (
        (
            ("**",),
            (
                "packages/io/**",
                "packages/io/pure/**",
                "packages/app/**",
                *TOOLING,
            ),
        ),
        (("packages/io/**",), ("packages/io/pure/**", *TOOLING)),
        (("packages/io/pure/**",), TOOLING),
        (("packages/app/**",), TOOLING),
    )


IN_ATOMS: Final = (
    "an effect in a component: run it in an atom of effect/reactivity"
)
EFFECT_HOOKS: Final = FrozenOrderedDict.of({
    "name": "react",
    "importNames": FrozenList(("useEffect", "useLayoutEffect")),
    "message": IN_ATOMS,
})


def test_the_shell_and_the_ui_may_not_import_each_other() -> None:
    _, shell, _, ui = overrides(NESTED, *NESTED_FILES)
    assert restriction(shell) == FrozenOrderedDict.of({
        "patterns": FrozenList((
            FrozenOrderedDict.of({
                "group": FrozenList(("@w/app", "@w/app/**")),
                "caseSensitive": True,
                "message": (
                    "the shell meets the UI only through contracts in core"
                ),
            }),
        )),
    })
    assert restriction(ui) == FrozenOrderedDict.of({
        "paths": FrozenList((EFFECT_HOOKS,)),
        "patterns": FrozenList((
            FrozenOrderedDict.of({
                "group": FrozenList(("@w/io", "@w/io/**")),
                "caseSensitive": True,
                "message": (
                    "the UI meets the shell only through contracts in core"
                ),
            }),
        )),
    })


def test_a_package_named_by_no_string_is_left_out_of_the_layers_names() -> None:
    texts = FrozenOrderedDict.of({
        "packages/io/package.json": dumps(
            FrozenOrderedDict.of({
                "name": 3,
                "standards": FrozenOrderedDict.of({"layer": "shell"}),
            }),
            default=dict,
        ),
        "packages/app/package.json": named("@w/app", "ui"),
    })
    *_, ui = overrides(texts, "packages/io/a.ts", "packages/app/c.tsx")
    assert restriction(ui) == FrozenOrderedDict.of({
        "paths": FrozenList((EFFECT_HOOKS,))
    })


def test_the_ui_may_not_import_reacts_effect_hooks() -> None:
    *_, ui = overrides(NESTED, *NESTED_FILES)
    assert restriction(ui).get("paths") == FrozenList((EFFECT_HOOKS,))
    alone = FrozenOrderedDict.of({
        "packages/app/package.json": named("@w/app", "ui"),
    })
    (_, only) = overrides(alone, "x.ts", "packages/app/c.tsx")
    assert restriction(only) == FrozenOrderedDict.of({
        "paths": FrozenList((EFFECT_HOOKS,))
    })


IN_BROWSER: Final = "a browser global in a component: reach it in an atom over @effect/platform-browser"


def ui_bans(config: str) -> Iterator[UiOverride]:
    return (
        decode_json(line.strip().removesuffix(","), schema=UiOverride)
        for line in config.splitlines()
        if "no-restricted-globals" in line
    )


def test_only_a_ui_package_bans_browser_globals() -> None:
    outcome = configured(NESTED, *NESTED_FILES)
    config = outcome.writes.get(OXLINT_IMPORTS, "")
    assert FrozenList(ui_bans(config)) == (
        FrozenOrderedDict.of({
            "files": declared_globs(("packages/app/**",)),
            "excludeFiles": declared_globs(TOOLING),
            "rules": FrozenOrderedDict.of({
                "no-restricted-globals": FrozenList((
                    "error",
                    FrozenOrderedDict.of({
                        "message": IN_BROWSER,
                        "name": "window",
                    }),
                    FrozenOrderedDict.of({
                        "message": IN_BROWSER,
                        "name": "document",
                    }),
                    FrozenOrderedDict.of({
                        "message": IN_BROWSER,
                        "name": "localStorage",
                    }),
                )),
                "no-restricted-properties": FrozenList((
                    "error",
                    *(
                        FrozenOrderedDict.of({
                            "message": IN_BROWSER,
                            "object": "globalThis",
                            "property": name,
                        })
                        for name in ("window", "document", "localStorage")
                    ),
                )),
            }),
        }),
        FrozenOrderedDict.of({
            "files": declared_globs(("packages/app/src/main.tsx",)),
            "excludeFiles": declared_globs(TOOLING),
            "rules": browser_bans("window", "localStorage"),
        }),
    )


def test_each_ui_package_bans_browser_globals_in_its_files() -> None:
    texts = FrozenOrderedDict.of({
        "a/package.json": named("@w/a", "ui"),
        "b/package.json": named("@w/b", "ui"),
    })
    outcome = configured(texts, "a/x.tsx", "b/y.tsx")
    config = outcome.writes.get(OXLINT_IMPORTS, "")
    restrictions = ui_bans(config)
    assert FrozenList(map(scope, restrictions)) == (
        (("a/**",), TOOLING),
        (("b/**",), TOOLING),
        (("a/src/main.tsx", "b/src/main.tsx"), TOOLING),
    )


CORE_MESSAGE: Final = (
    "the core imports only core packages, Effect's modules that hold data or"
    " describe effects, and HTTP API and RPC definitions; another module takes"
    " a purity:<module> exception"
)
RUNS: Final = "runs an effect: return the effect and run it in the shell"
EFFECT_MODULES: Final = (
    "Array",
    "Cause",
    "Clock",
    "Config",
    "Context",
    "Data",
    "Duration",
    "Effect",
    "Equal",
    "Exit",
    "Fiber",
    "Hash",
    "Layer",
    "Match",
    "Number",
    "Option",
    "Order",
    "Random",
    "Record",
    "Ref",
    "Result",
    "Schedule",
    "Schema",
    "Scope",
    "Sink",
    "Stream",
    "String",
    "Struct",
)
RUNNERS: Final = FrozenOrderedDict.of({
    "Effect": (
        "runCallback",
        "runCallbackWith",
        "runFork",
        "runForkWith",
        "runPromise",
        "runPromiseExit",
        "runPromiseExitWith",
        "runPromiseWith",
        "runSync",
        "runSyncExit",
        "runSyncExitWith",
        "runSyncWith",
    ),
    "Layer": ("forkMemoMapUnsafe", "launch", "makeMemoMapUnsafe"),
    "Ref": ("getUnsafe", "makeUnsafe"),
    "Scope": ("closeUnsafe", "forkUnsafe", "makeUnsafe"),
})
UNORDERED: Final = "iterates in hash order: use a ReadonlyMap or a ReadonlySet"
CORE_GROUP: Final = (
    "**",
    "!./**",
    "!#*",
    "!#*/**",
    "!../**",
    "!root",
    "!root/**",
    "**/*/root",
    "!@w/pure",
    "!@w/pure/**",
    "!effect",
    "**/*/effect",
    "!effect/Function",
    "!effect/HashMap",
    "!effect/HashSet",
    "!effect/http-api",
    "!effect/rpc",
    *(f"!effect/{name}" for name in EFFECT_MODULES),
    "!effect/http-api/HttpApi",
    "!effect/http-api/HttpApiEndpoint",
    "!effect/http-api/HttpApiError",
    "!effect/http-api/HttpApiGroup",
    "!effect/http-api/HttpApiMiddleware",
    "!effect/http-api/HttpApiSchema",
    "!effect/http-api/HttpApiSecurity",
    "!effect/rpc/Rpc",
    "!effect/rpc/RpcGroup",
    "!effect/rpc/RpcMiddleware",
    "!effect/rpc/RpcSchema",
)


def paths(override: ImportOverride) -> FrozenList[ImportPath]:
    return FrozenList(restriction(override).get("paths", ()))


def allowed(
    override: ImportOverride,
) -> OrderedMapping[str, OrderedSequence[str] | None]:
    return FrozenOrderedDict(
        (str(path.get("name")), path.get("allowImportNames"))
        for path in paths(override)
    )


RUN_IMPORTS: Final = FrozenList(
    FrozenOrderedDict.of({
        "name": f"effect/{module}",
        "importNames": FrozenList(names),
        "message": RUNS,
    })
    for module, names in RUNNERS.items()
)


def test_the_core_imports_core_packages_and_effects_pure_modules() -> None:
    root, _, pure, _ = overrides(NESTED, *NESTED_FILES)
    expected = FrozenOrderedDict.of({
        "paths": FrozenList((
            FrozenOrderedDict.of({
                "name": "effect",
                "allowImportNames": FrozenList((
                    *EFFECT_MODULES,
                    "flow",
                    "pipe",
                )),
                "message": CORE_MESSAGE,
            }),
            FrozenOrderedDict.of({
                "name": "effect/Function",
                "allowImportNames": FrozenList(("flow", "pipe")),
                "message": CORE_MESSAGE,
            }),
            FrozenOrderedDict.of({
                "name": "effect/http-api",
                "allowImportNames": FrozenList((
                    "HttpApi",
                    "HttpApiEndpoint",
                    "HttpApiError",
                    "HttpApiGroup",
                    "HttpApiMiddleware",
                    "HttpApiSchema",
                    "HttpApiSecurity",
                )),
                "message": CORE_MESSAGE,
            }),
            FrozenOrderedDict.of({
                "name": "effect/rpc",
                "allowImportNames": FrozenList((
                    "Rpc",
                    "RpcGroup",
                    "RpcMiddleware",
                    "RpcSchema",
                )),
                "message": CORE_MESSAGE,
            }),
            FrozenOrderedDict.of({
                "name": "effect/HashMap",
                "message": UNORDERED,
            }),
            FrozenOrderedDict.of({
                "name": "effect/HashSet",
                "message": UNORDERED,
            }),
            *RUN_IMPORTS,
        )),
        "patterns": FrozenList((
            FrozenOrderedDict.of({
                "group": FrozenList(CORE_GROUP),
                "caseSensitive": True,
                "message": CORE_MESSAGE,
                "allowTypeImports": True,
            }),
        )),
    })
    assert restriction(root) == expected
    assert restriction(pure) == expected


def run_bans(config: str) -> Iterator[UiOverride]:
    return (
        decode_json(line.strip().removesuffix(","), schema=UiOverride)
        for line in config.splitlines()
        if '"no-restricted-imports"' in line
        and '"no-restricted-properties"' in line
    )


def test_only_a_core_package_bans_the_calls_that_run_an_effect() -> None:
    config = configured(NESTED, *NESTED_FILES).writes.get(OXLINT_IMPORTS, "")
    banned = FrozenList(
        FrozenOrderedDict.of({
            "message": RUNS,
            "object": module,
            "property": name,
        })
        for module, names in RUNNERS.items()
        for name in names
    )
    bans = FrozenList(run_bans(config))
    assert FrozenList(map(scope, bans)) == (
        (
            ("**",),
            (
                "packages/io/**",
                "packages/io/pure/**",
                "packages/app/**",
                *TOOLING,
            ),
        ),
        (("packages/io/pure/**",), TOOLING),
    )
    for ban in bans:
        rules = ban.get("rules")
        assert rules.get("no-restricted-properties") == FrozenList((
            "error",
            *banned,
        ))


def test_only_the_core_s_pattern_lets_type_imports_through() -> None:
    config = configured(NESTED, *NESTED_FILES).writes.get(OXLINT_IMPORTS, "")
    lines = FrozenList(
        line for line in config.splitlines() if '"patterns"' in line
    )
    allowing = FrozenList(line for line in lines if TYPE_IMPORTS in line)
    assert len(lines) == len(NESTED_FILES)
    assert len(allowing) == len(NESTED_FILES) - 2


def test_the_core_imports_its_own_packages_subpath_imports() -> None:
    root, _, pure, _ = overrides(NESTED, *NESTED_FILES)
    for override in (root, pure):
        assert "!#*" in group(override)
        assert "!#*/**" in group(override)


def test_a_purity_exception_allows_its_module_in_its_core_files() -> None:
    texts = FrozenOrderedDict.of({
        **NESTED,
        "exceptions.toml": entry("x.ts", rule="purity:lodash")
        + entry("x.ts", rule="purity:effect/http-api")
        + entry("*.ts", rule="purity:@w/io")
        + entry("packages/io/a.ts", rule="purity:other"),
    })
    *layers, excepted, wider = overrides(
        texts,
        *NESTED_FILES,
        "y.ts",
        "z.ts",
        "packages/app/d.ts",
    )
    assert len(layers) == len(NESTED)
    assert scope(wider) == (("y.ts", "z.ts"), TOOLING)
    assert group(wider) == (*CORE_GROUP, "!@w/io", "!@w/io/**")
    assert scope(excepted) == (("x.ts",), TOOLING)
    assert group(excepted) == (
        *CORE_GROUP,
        "!lodash",
        "!lodash/**",
        "**/*/lodash",
        "!effect/http-api",
        "!effect/http-api/**",
        "!@w/io",
        "!@w/io/**",
    )
    assert "effect/http-api" not in allowed(excepted)
    assert "effect" in allowed(excepted)


def test_relative_imports_follow_the_targets_nearest_layer() -> None:
    importer = "x.ts"
    blocked = "././packages/io/a.ts"
    reexport = "./packages/app/../io/a.ts"
    kept = "./packages/io/pure/b.ts"
    texts = FrozenOrderedDict.of({
        **NESTED,
        importer: web_fixture(
            "test_typescript_layers/nearest-layer-imports-template.ts"
        )
        .replace("__BLOCKED__", blocked)
        .replace("__REEXPORT__", reexport)
        .replace("__KEPT__", kept),
        "exceptions.toml": entry(importer, rule="purity:lodash"),
    })
    *_, relative = overrides(texts, *NESTED_FILES)
    assert scope(relative) == (("x.ts",), TOOLING)
    assert group(relative) == (
        *CORE_GROUP,
        "!lodash",
        "!lodash/**",
        "**/*/lodash",
    )
    assert FrozenList(allowed(relative)) == (
        "effect",
        "effect/Function",
        "effect/http-api",
        "effect/rpc",
        "effect/HashMap",
        "effect/HashSet",
        "effect/Effect",
        "effect/Layer",
        "effect/Ref",
        "effect/Scope",
        blocked,
        reexport,
    )


def test_a_purity_exception_for_effect_keeps_hash_maps_banned() -> None:
    texts = FrozenOrderedDict.of({
        **NESTED,
        "exceptions.toml": entry("x.ts", rule="purity:effect"),
    })
    *_, excepted = overrides(texts, *NESTED_FILES)
    assert allowed(excepted) == FrozenOrderedDict.of({
        "effect": None,
        "effect/HashMap": None,
        "effect/HashSet": None,
        "effect/Effect": None,
        "effect/Layer": None,
        "effect/Ref": None,
        "effect/Scope": None,
    })
    (barrel, *_) = paths(excepted)
    assert barrel == FrozenOrderedDict.of({
        "name": "effect",
        "importNames": FrozenList(("HashMap", "HashSet")),
        "message": UNORDERED,
    })


def test_oxlint_config_writes_nothing_on_an_unknown_layer() -> None:
    texts = FrozenOrderedDict.of({"package.json": manifest("domain")})
    assert configured(texts, "x.ts") == Outcome(
        lines=FrozenList((
            f'package.json: standards.layer is "domain"; {USE}',
        )),
        status=1,
    )


def test_the_map_of_code_leaves_tests_and_tool_configs_out() -> None:
    files = (
        "src/a.ts",
        "src/a.test.ts",
        "src/view.test.tsx",
        "src/a.spec.ts",
        "src/script.test.mjs",
        "src/ui.spec.jsx",
        "packages/p/test/helpers.ts",
        "packages/p/test/data.json",
        "packages/p/tests/helpers.cts",
        "packages/p/__tests__/helpers.js",
        "vitest.config.ts",
        "packages/p/vite.config.mts",
        "vitest.setup.ts",
        "vitest.fast-check.projects.ts",
        "packages/p/vitest.fast-check.setup.ts",
        "src/view.tsx",
    )
    selected = layering.code(map(PurePosixPath, files))
    result = laid_out(
        (file.as_posix() for file in selected), FrozenOrderedDict()
    )
    (code,) = result.lines
    assert decode_json(code, schema=list[dict[str, str]]) == [
        FrozenOrderedDict.of({
            "layer": "core",
            "folder": ".",
            "path": "src/a.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "core",
            "folder": ".",
            "path": "src/view.tsx",
        }),
    ]
    (all_files,) = laid_out(files, FrozenOrderedDict()).lines
    assert len(decode_json(all_files, schema=list[dict[str, str]])) == len(
        files,
    )


def test_the_layer_map_round_trips_tabs_and_newlines_in_paths() -> None:
    folder = "ui\tpackage"
    path = f"{folder}/new\nview.tsx"
    texts = FrozenOrderedDict.of({f"{folder}/package.json": manifest("ui")})
    (document,) = laid_out((path,), texts).lines
    assert decode_json(document, schema=list[dict[str, str]]) == [
        FrozenOrderedDict.of({"layer": "ui", "folder": folder, "path": path}),
    ]


def test_the_layer_map_without_files_is_an_empty_json_array() -> None:
    assert laid_out((), FrozenOrderedDict()) == Outcome(
        lines=FrozenList(("[]",))
    )


SPLIT: Final = FrozenOrderedDict.of({
    "packages/io/package.json": named("@w/io", "shell"),
    "packages/app/package.json": named("@w/app", "ui"),
})


def test_a_relative_import_into_the_opposite_layer_is_restricted() -> None:
    importer = "packages/io/a.ts"
    texts = FrozenOrderedDict.of({
        **SPLIT,
        importer: (
            web_fixture(
                "test_typescript_layers/a-relative-import-into-the-opposite-layer-is-restricted.ts"
            )
        ),
    })
    *_, relative = overrides(texts, importer, "packages/app/c.tsx")
    assert scope(relative) == ((importer,), TOOLING)
    assert paths(relative) == (
        FrozenOrderedDict.of({
            "name": "../app/c",
            "message": "the shell meets the UI only through contracts in core",
        }),
    )


def test_a_relative_import_leaving_the_project_is_not_restricted() -> None:
    importer = "packages/io/a.ts"
    texts = FrozenOrderedDict.of({
        "package.json": named("@w/root", "ui"),
        "packages/io/package.json": named("@w/io", "shell"),
        importer: (
            web_fixture(
                "test_typescript_layers/a-relative-import-leaving-the-project-is-not-restricted.ts"
            )
        ),
    })
    *_, relative = overrides(texts, importer, "src/x.ts")
    assert scope(relative) == ((importer,), TOOLING)
    assert FrozenList(path.get("name") for path in paths(relative)) == (
        "../../src/x",
    )


def test_an_unreadable_manifest_is_refused_naming_its_path() -> None:
    texts = FrozenOrderedDict.of({"packages/a/package.json": "["})
    package = layering.package_at(
        manifests(texts), folder=PurePosixPath("packages/a")
    )
    assert refusal(
        package,
    ).startswith("packages/a/package.json: ")


def browser_bans(*names: str) -> FrozenOrderedDict[str, JsonValue]:
    return FrozenOrderedDict.of({
        "no-restricted-globals": FrozenList((
            "error",
            *(
                FrozenOrderedDict.of({"message": IN_BROWSER, "name": name})
                for name in names
            ),
        )),
        "no-restricted-properties": FrozenList((
            "error",
            *(
                FrozenOrderedDict.of({
                    "message": IN_BROWSER,
                    "object": "globalThis",
                    "property": name,
                })
                for name in names
            ),
        )),
    })


def test_a_mount_may_reach_the_document_but_no_other_browser_global() -> None:
    files = ("packages/app/c.tsx", "packages/io/a.ts")
    located = layering.placed(
        map(PurePosixPath, files), manifests=manifests(SPLIT)
    )
    placements = ok(
        located,
    ).placements
    configured_ui = layering.ui_overrides(placements)
    assert FrozenList(ui_bans(configured_ui)) == (
        FrozenOrderedDict.of({
            "files": declared_globs(("packages/app/**",)),
            "excludeFiles": declared_globs(TOOLING),
            "rules": browser_bans("window", "document", "localStorage"),
        }),
        FrozenOrderedDict.of({
            "files": declared_globs(("packages/app/src/main.tsx",)),
            "excludeFiles": declared_globs(TOOLING),
            "rules": browser_bans("window", "localStorage"),
        }),
    )


def test_only_a_shell_package_may_import_node_modules() -> None:
    files = ("packages/app/c.tsx", "packages/io/a.ts")
    located = layering.placed(
        map(PurePosixPath, files), manifests=manifests(SPLIT)
    )
    placements = ok(
        located,
    ).placements
    override = layering.shell_overrides(placements)
    assert decode_json(
        override.strip().removesuffix(","),
        schema=FrozenOrderedDict[str, JsonValue],
    ) == FrozenOrderedDict.of({
        "files": ["packages/io/**"],
        "excludeFiles": [],
        "rules": FrozenOrderedDict.of({"import/no-nodejs-modules": "off"}),
    })


def test_the_same_restrictions_in_different_orders_share_one_override() -> None:
    first = "./packages/io/a.ts"
    second = "./packages/io/b.ts"
    template = web_fixture(
        "test_typescript_layers/nearest-layer-imports-template.ts"
    ).replace("__KEPT__", "./packages/io/pure/b.ts")
    texts = FrozenOrderedDict.of({
        **NESTED,
        "x.ts": template.replace("__BLOCKED__", first).replace(
            "__REEXPORT__", second
        ),
        "y.ts": template.replace("__BLOCKED__", second).replace(
            "__REEXPORT__", first
        ),
    })
    *_, relative = overrides(texts, *NESTED_FILES, "y.ts", "packages/io/b.ts")
    assert scope(relative) == (("x.ts", "y.ts"), TOOLING)
    assert FrozenList(
        name for name in allowed(relative) if name.startswith(".")
    ) == (first, second)


def test_each_layer_accepts_itself_and_core_only() -> None:
    for source in layering.Layer:
        for target in layering.Layer:
            assert source.rejects(target) == (
                target is not source and target is not layering.Layer.CORE
            )
