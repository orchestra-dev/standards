from json import dumps
from typing import Final
lazy from collections.abc import Iterable

from standards_testkit.catalogued import Case, fixture_files
from standards_testkit.helpers import decode_json, entry
from standards_testkit.recordings import recorded
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)

from tests.cases import BASELINE, EXAMPLE, RECORDED
from tests.web_fixtures import web_fixture

DEPENDENCIES: Final = FrozenList("dependencies", "devDependencies")


INDEX: Final = BASELINE.get("packages/core/src/index.ts", "")


CASING: Final = web_fixture("behaviours/casing.ts")


CASED: Final = web_fixture("behaviours/cased.ts")


def casing(imported: str, name: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "packages/core/src/casing.ts": CASING,
        "packages/core/src/casing.test.ts": CASED,
        "packages/core/src/index.ts": (
            web_fixture("behaviours/casing-template.ts").replace(
                "__VALUE__", imported
            )
            + INDEX.replace("${greeting.name}", f"${{{name}}}")
        ),
    })


HELPER: Final = FrozenOrderedDict.of({
    "packages/core/test/named.ts": web_fixture("behaviours/helper-named.ts"),
})


def piped(manifest: str) -> FrozenOrderedDict[str, str]:
    fields = decode_json(
        (EXAMPLE / manifest).read_text(),
        schema=dict[str, JsonValue],
    )
    keys = FrozenList.of(fields)
    at = min(keys.index(key) for key in DEPENDENCIES if key in fields)
    entries = FrozenList.of(fields.items())
    piping = FrozenOrderedDict.of({
        **FrozenOrderedDict.of_pairs(entries[:at]),
        "scripts": FrozenOrderedDict.of({
            "pipe": "wasm-pack build ../crates/web"
        }),
        **FrozenOrderedDict.of_pairs(entries[at:]),
    })
    return FrozenOrderedDict.of({
        manifest: f"{dumps(piping, indent=2, default=dict)}\n",
    })


def binary_exception(
    pattern: str,
    binaries: str,
) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "exceptions.toml": (
            "[[exception]]\n"
            f'path = "{pattern}"\n'
            'rule = "unused"\n'
            'reason = "a Rust tool installed outside npm"\n'
            f"binaries = {binaries}\n"
        ),
    })


NAMED: Final = web_fixture("behaviours/named.ts")


CLI: Final = FrozenOrderedDict.of({
    "src/cli.ts": (web_fixture("behaviours/cli-cli.ts")),
    "src/extra.ts": (web_fixture("behaviours/cli-extra.ts")),
})


KNIP: Final = BASELINE.get("knip.json", "")


def exporting_every_source() -> str:
    path = EXAMPLE / "packages/core/package.json"
    export = '"exports": "./src/index.ts"'
    text = path.read_text()
    assert export in text
    return text.replace(
        export,
        '"exports": {".": "./src/index.ts", "./*": "./src/*.ts"}',
    )


def depending_on_vue() -> str:
    path = EXAMPLE / "packages/ui/package.json"
    used = '"react": "19.3.1"'
    text = path.read_text()
    assert used in text
    return text.replace(used, f'{used},\n    "vue": "3.5.13"')


GENERATED: Final = FrozenOrderedDict.of({
    "packages/core/src/core.ts": (web_fixture("behaviours/generated-core.ts")),
    "packages/core/src/generated/api.ts": (
        web_fixture("behaviours/generated-api.ts")
    ),
    "packages/core/src/index.ts": (
        web_fixture("behaviours/project-source-template.ts").replace(
            "__VALUE__", INDEX
        )
    ),
    "exceptions.toml": (
        "[[exception]]\n"
        'path = "packages/core/src/generated/**"\n'
        'rule = "unused"\n'
        'reason = "a fixture"\n'
    ),
})


def with_unused_dev_dependency() -> str:
    path = EXAMPLE / "packages/ui/package.json"
    used = '"@types/react": "19.3.0"'
    text = path.read_text()
    assert used in text
    return text.replace(used, f'{used},\n    "left-pad": "1.3.0"')


TABBED: Final = web_fixture("behaviours/tabbed.ts")


def unsorted_package() -> str:
    path = EXAMPLE / "packages/core/package.json"
    lines = path.read_text().splitlines(keepends=True)
    named = next(index for index, line in enumerate(lines) if '"name"' in line)
    private = lines.pop(named + 1)
    assert '"private"' in private
    lines.insert(named, private)
    return "".join(lines)


DEFERRED: Final = web_fixture("behaviours/deferred.ts")


STARTED: Final = web_fixture("behaviours/started.ts")


MASKED: Final = web_fixture("behaviours/masked.ts")


TIMED: Final = web_fixture("behaviours/timed.ts")


NEGATED: Final = web_fixture("behaviours/negated.ts")


BOOLEAN_ASSERTIONS: Final = web_fixture("behaviours/boolean-assertions.ts")


DOUBLED: Final = web_fixture("behaviours/doubled.ts")


EQUALITY_ASSERTIONS: Final = web_fixture("behaviours/equality-assertions.ts")


TAGGED: Final = web_fixture("behaviours/tagged.ts")


ADAPTED: Final = web_fixture("behaviours/adapted.ts")


COMBINED: Final = web_fixture("behaviours/combined.ts")


ENTRY_CALL: Final = web_fixture("behaviours/entry-call.ts")


HOOKED: Final = web_fixture("behaviours/hooked.tsx")


PICTURED: Final = web_fixture("behaviours/pictured.tsx")


INDEXED: Final = web_fixture("behaviours/indexed.tsx")


PRESSED: Final = web_fixture("behaviours/pressed.tsx")


FLOATING: Final = web_fixture("behaviours/floating.ts")


MISTYPED: Final = web_fixture("behaviours/mistyped.ts")


RETURNED: Final = web_fixture("behaviours/returned.ts")


OWNED: Final = web_fixture("behaviours/owned.ts")


TESTED: Final = """import { greet } from "./index.ts";
import { expect, {name} } from "{module}";

{name}("greets", () => {
	expect(greet({ name: "Ada" })).toBe("Hello, Ada");
});
"""


EXTENDING: Final = web_fixture("behaviours/extending.ts")


LAYERS: Final = FrozenList("core", "shell", "ui")


AWAITED: Final = web_fixture("behaviours/awaited.ts")


PROMISED: Final = web_fixture("behaviours/promised.ts")


CHAINED: Final = web_fixture("behaviours/chained.ts")


LOGGED: Final = web_fixture("behaviours/logged.ts")


BANS: Final = FrozenOrderedDict.of({
    "awaited": ("oxc(no-async-await)", AWAITED),
    "promised": ("promise(avoid-new)", PROMISED),
    "chained": ("eslint(no-restricted-properties)", CHAINED),
    "dated": ("eslint(no-restricted-globals)", TIMED),
    "rolled": (
        "eslint(no-restricted-properties)",
        web_fixture("behaviours/bans.ts"),
    ),
    "identified": (
        "eslint(no-restricted-globals)",
        web_fixture("behaviours/bans-3.ts"),
    ),
    "timed": (
        "eslint(no-restricted-globals)",
        web_fixture("behaviours/bans-5.ts"),
    ),
    "logged": (web_fixture("behaviours/bans-7.ts"), LOGGED),
})


EFFECTFUL: Final = web_fixture("behaviours/effectful.ts")


NODE_IMPORTS: Final = FrozenOrderedDict.of({
    "packages/core/src/read.ts": (
        web_fixture("behaviours/node-imports-read.ts")
    ),
    "paths.config.ts": (web_fixture("behaviours/node-imports-paths-config.ts")),
    "packages/core/src/tested.test.ts": TESTED.replace("{name}", "it").replace(
        "{module}",
        "node:test",
    ),
})


def importing(module: str) -> str:
    return web_fixture("behaviours/importing-template.ts").replace(
        "__VALUE__", module
    )


CROSSINGS: Final = FrozenOrderedDict.of({
    "packages/core/src/crossing.ts": "@fixture/shell",
    "packages/ui/src/crossing.ts": "@fixture/shell",
    "packages/shell/src/crossing.ts": "@fixture/ui",
})


PROJECT_IMPORTS: Final = web_fixture("behaviours/project-imports.ts")


DESCRIBED: Final = web_fixture("behaviours/described.ts")
RUN_CALLS: Final = FrozenOrderedDict.of({
    "packages/core/src/promised.ts": (
        web_fixture("behaviours/run-calls-promised.ts")
    ),
    "packages/core/src/synced.ts": (
        web_fixture("behaviours/run-calls-synced.ts")
    ),
    "packages/core/src/launched.ts": (
        web_fixture("behaviours/run-calls-launched.ts")
    ),
})


HASHED: Final = web_fixture("behaviours/hashed.ts")


REACTED: Final = web_fixture("behaviours/reacted.ts")


SUBPATH: Final = web_fixture("behaviours/subpath.ts")


EXPORTED: Final = '"exports": "./src/index.ts",\n'


IMPORTS: Final = """  "imports": {
    "#greet": "./src/internal/greet.ts",
    "#internal/*": "./src/internal/*"
  },
"""


def component(name: str, imports: str, body: str) -> str:
    template = web_fixture("behaviours/component-template.tsx")
    return (
        template
        .replace("__IMPORTS__", imports)
        .replace("__NAME__", name)
        .replace("__BODY__", body)
    )


EFFECTED: Final = """import type { ReactElement } from "react";
import { {hook} } from "react";

interface Shown {
	readonly onShow: () => void;
}

export const {name} = ({ onShow }: Shown): ReactElement => {
	{hook}(() => {
		onShow();
	}, [onShow]);
	return <p />;
};
"""


UI_BANS: Final = FrozenOrderedDict.of({
    "packages/ui/src/effected.tsx": (
        "eslint(no-restricted-imports)",
        EFFECTED.replace("{hook}", "useEffect").replace("{name}", "Effected"),
    ),
    "packages/ui/src/laid.tsx": (
        "eslint(no-restricted-imports)",
        EFFECTED.replace("{hook}", "useLayoutEffect").replace("{name}", "Laid"),
    ),
    "packages/ui/src/windowed.tsx": (
        "eslint(no-restricted-globals)",
        component(
            "Windowed", "", web_fixture("behaviours/ui-bans-windowed.tsx")
        ),
    ),
    "packages/ui/src/documented.tsx": (
        "eslint(no-restricted-globals)",
        component(
            "Documented", "", web_fixture("behaviours/ui-bans-documented.tsx")
        ),
    ),
    "packages/ui/src/stored.tsx": (
        "eslint(no-restricted-globals)",
        component("Stored", "", web_fixture("behaviours/ui-bans-stored.tsx")),
    ),
    "packages/ui/src/reached.tsx": (
        "eslint(no-restricted-properties)",
        component("Reached", "", web_fixture("behaviours/ui-bans-reached.tsx")),
    ),
})


TOGGLED: Final = web_fixture("behaviours/toggled.tsx")


EVERYWHERE: Final = FrozenOrderedDict.of({
    "fetched.ts": (
        "eslint(no-restricted-globals)",
        web_fixture("behaviours/everywhere-fetched.ts"),
    ),
    "waited.ts": (
        "eslint(no-restricted-globals)",
        web_fixture("behaviours/everywhere-waited.ts"),
    ),
    "argued.ts": (
        "eslint(no-restricted-globals)",
        web_fixture("behaviours/everywhere-argued.ts"),
    ),
    "reached.ts": (
        "eslint(no-restricted-properties)",
        web_fixture("behaviours/everywhere-reached.ts"),
    ),
    "stamped.ts": (
        "eslint(no-restricted-properties)",
        web_fixture("behaviours/everywhere-stamped.ts"),
    ),
})


TITLED: Final = web_fixture("behaviours/titled.ts")


def behaviour(
    name: str,
    check: str,
    files: OrderedMapping[str, str],
    removed: Iterable[str] = (),
) -> tuple[str, Case]:
    return name, Case(
        rule=check,
        check=check,
        files=FrozenOrderedDict.of_pairs(fixture_files(files)),
        recorded=recorded(RECORDED, name=name),
        record=name,
        removed=FrozenList.of(removed),
    )


def exception(pattern: str, rule: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "exceptions.toml": entry(pattern, rule=rule, reason="a fixture"),
    })


def extending(rules: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "oxlint.config.ts": EXTENDING.replace("{rules}", rules),
    })


def unused_package() -> str:
    manifest = decode_json(
        (EXAMPLE / "package.json").read_text(),
        schema=dict[str, JsonValue],
    )
    dependencies = manifest.get("devDependencies")
    assert isinstance(dependencies, dict)
    return dumps(
        FrozenOrderedDict.of({
            **manifest,
            "devDependencies": FrozenOrderedDict.of({
                **dependencies,
                "picocolors": "1.1.1",
            }),
        }),
        default=dict,
    )


KINDS_OF_RULE: Final = FrozenList(
    (
        "packages/core/src/deferred.ts",
        "eslint(no-restricted-globals)",
        DEFERRED,
    ),
    (
        "packages/core/src/started.ts",
        "typescript(no-floating-promises)",
        STARTED,
    ),
    ("packages/core/src/masked.ts", "eslint(no-bitwise)", MASKED),
)
REACT_PLUGINS: Final = FrozenList(
    ("packages/core/src/hooked.tsx", "react-hooks(rules-of-hooks)", HOOKED),
    ("packages/core/src/pictured.tsx", "jsx-a11y(alt-text)", PICTURED),
    ("packages/core/src/indexed.tsx", "react(no-array-index-key)", INDEXED),
    (
        "packages/core/src/pressed.tsx",
        "react-perf(jsx-no-new-function-as-prop)",
        PRESSED,
    ),
)
TAGGED_PATH: Final = "packages/core/src/tagged.ts"
PRIVATE_PATH: Final = "packages/core/src/private.ts"
TEST_CALLS: Final = FrozenList(
    "packages/shell/src/entry.test.ts", "packages/shell/test/entry.ts"
)
EXCEPTED: Final = "packages/core/src/excepted.ts"
DESCRIBED_PATH: Final = "packages/core/src/described.ts"
UNEXCEPTED: Final = "packages/core/src/unexcepted.ts"
TESTED_PATH: Final = "packages/core/src/tested.test.ts"
HOOKED_PATH: Final = "packages/core/src/hooked.tsx"
BANNED: Final = FrozenOrderedDict.of_pairs(
    (f"packages/{layer}/src/{name}.ts", (rule, text))
    for layer in LAYERS
    for name, (rule, text) in BANS.items()
)
EFFECTFUL_PATHS: Final = FrozenList.of(
    f"packages/{layer}/src/effectful.ts" for layer in ("shell", "ui")
)
READ: Final = "packages/core/src/read.ts"
FOLDER: Final = "packages/core/src"
ALLOWED_IMPORT: Final = f"{FOLDER}/allowed.ts"
TOGGLED_PATH: Final = "packages/ui/src/toggled.tsx"
UI_EVERYWHERE: Final = FrozenOrderedDict.of_pairs(
    (f"packages/{layer}/src/{name}", found)
    for layer in ("core", "ui")
    for name, found in EVERYWHERE.items()
)
TITLED_PATHS: Final = FrozenList.of(
    f"packages/{layer}/src/titled.ts" for layer in ("core", "shell")
)
MAIN: Final = "packages/ui/src/main.tsx"
MOUNT_AGAIN: Final = web_fixture("behaviours/mount-again.tsx")

MOUNT_DOCUMENT: Final = FrozenOrderedDict.of({
    MAIN: MOUNT_AGAIN.replace(
        web_fixture("behaviours/mount-document.ts"),
        "Date.now() ? document.body : globalThis.document.body",
    )
    + web_fixture("behaviours/mount-document-3.ts"),
    "packages/ui/src/other.ts": (
        web_fixture("behaviours/mount-document-other.ts")
    ),
})
INDEXED_SOURCE: Final = "packages/core/src/indexed.ts"
COMPILER_OPTIONS: Final = FrozenOrderedDict.of({
    "tsconfig.json": """{
  // The project compiler option is overridden by the standard's config.
  "extends": "./tsconfig.base.json",
  "compilerOptions": { "strict": true, "noUncheckedIndexedAccess": false },
  "include": ["packages/*/src", "packages/*/main.ts"],
}
""",
    **extending('{ "typescript/no-unnecessary-condition": "error" }'),
    INDEXED_SOURCE: web_fixture("behaviours/compiler-options.ts"),
    "packages/shell/src/floating.ts": FLOATING,
})
SHARED_SOURCE: Final = "packages/core/shared/values.ts"
SEPARATE_SOURCE: Final = "packages/core/separate/indexed.ts"
ROOT_MEMBERS: Final = FrozenOrderedDict.of({
    "tsconfig.json": """{
  "extends": "./tsconfig.base.json",
  "compilerOptions": {
    "strict": true,
    "paths": { "#values": ["./packages/core/shared/values.ts"] }
  },
  "include": ["packages/*/src", "packages/*/main.ts"]
}
""",
    "packages/core/tsconfig.json": """{
  "extends": "../../tsconfig.json",
  "compilerOptions": { "noUncheckedIndexedAccess": false },
  "include": ["src", "shared", "separate"]
}
""",
    **extending('{ "typescript/no-unnecessary-condition": "error" }'),
    "packages/core/src/tsconfig.json": (
        '{"extends":"../tsconfig.json", "include":["."]}'
    ),
    SHARED_SOURCE: web_fixture("behaviours/root-members.ts"),
    INDEXED_SOURCE: web_fixture("behaviours/root-members-3.ts"),
    SEPARATE_SOURCE: web_fixture("behaviours/root-members-5.ts"),
})
PURITY: Final = "packages/core/src/purity.ts"
CLEAN: Final = web_fixture("behaviours/clean.ts")
LOCAL_ROOT: Final = "packages/core/src"
LOCAL_PATHS: Final = FrozenList("selected.ts", "ordinary.ts", "ignored.ts")
LOCAL_PLUGINS: Final = FrozenOrderedDict.of({
    "oxlint.config.ts": web_fixture(
        "behaviours/local-plugins-oxlint-config.ts"
    ),
    "lint-settings.mjs": web_fixture(
        "behaviours/local-plugins-lint-settings.ts"
    ),
    "local-lint.mjs": web_fixture("behaviours/local-plugins-local-lint.ts"),
    **{
        f"{LOCAL_ROOT}/{path}": web_fixture("behaviours/local-plugins.ts")
        for path in LOCAL_PATHS
    },
})
FLAGS: Final = "src/flags.mjs"
UI_EXTRA: Final = "packages/ui/src/extra.ts"
OVERRIDDEN: Final = web_fixture("behaviours/overridden.ts")
BROWSER_GLOBAL: Final = "lint/eslint/no-restricted-globals"
MISSING_PLUGIN: Final = web_fixture("behaviours/missing-plugin.ts")
TABBED_PATH: Final = "packages/core/src/tabbed.ts"
CORE_MANIFEST: Final = "packages/core/package.json"
MISTYPED_PATH: Final = "packages/core/src/mistyped.ts"
FLOATING_PATH: Final = "packages/shell/src/floating.ts"


BEHAVIOURS: Final = FrozenOrderedDict(
    behaviour(
        "only-a-test-imports",
        "unused",
        casing("upper", "upper(greeting.name)"),
    ),
    behaviour(
        "an-entry-imports",
        "unused",
        casing("lower, upper", "lower(upper(greeting.name))"),
    ),
    behaviour("helper-unimported", "unused-tests", HELPER),
    behaviour(
        "helper-excepted",
        "unused-tests",
        FrozenOrderedDict.of({
            **HELPER,
            **exception("packages/core/test/**", "unused"),
        }),
    ),
    behaviour("unlisted-binary", "unused-tests", piped("package.json")),
    behaviour(
        "binary-excepted",
        "unused-tests",
        FrozenOrderedDict.of({
            **piped("package.json"),
            **binary_exception("package.json", '["wasm-pack"]'),
        }),
    ),
    behaviour(
        "stale-name",
        "unused-tests",
        FrozenOrderedDict.of({
            **piped(CORE_MANIFEST),
            **binary_exception(CORE_MANIFEST, '["wasm-pack", "cargo"]'),
        }),
    ),
    behaviour(
        "fallback-stryker",
        "unused-tests",
        FrozenOrderedDict(),
        ("stryker.config.json",),
    ),
    behaviour(
        "fallback-stryker-unused",
        "unused-tests",
        FrozenOrderedDict.of({"package.json": unused_package()}),
        ("stryker.config.json",),
    ),
    behaviour(
        "helper-imported",
        "unused",
        FrozenOrderedDict.of({
            **HELPER,
            "packages/core/src/named.test.ts": NAMED,
        }),
    ),
    behaviour("default-entry", "unused", CLI),
    behaviour(
        "declared-entry",
        "unused",
        FrozenOrderedDict.of({
            **CLI,
            "knip.json": dumps(
                FrozenOrderedDict.of({
                    **decode_json(KNIP, schema=dict[str, JsonValue]),
                    "entry": FrozenList("src/cli.ts!"),
                }),
                default=dict,
            ),
        }),
    ),
    behaviour(
        "exports-pattern",
        "unused",
        FrozenOrderedDict.of({
            CORE_MANIFEST: exporting_every_source(),
            "packages/core/src/casing.ts": CASING,
            "packages/core/src/casing.test.ts": CASED,
        }),
    ),
    behaviour(
        "unimported-vue",
        "unused",
        FrozenOrderedDict.of({
            "packages/ui/package.json": depending_on_vue(),
            "packages/ui/src/Dead.vue": web_fixture(
                "behaviours/behaviours-Dead.html"
            ),
        }),
    ),
    behaviour("generated-excepted", "unused", GENERATED),
    behaviour(
        "dev-dependency",
        "unused",
        FrozenOrderedDict.of({
            "packages/ui/package.json": with_unused_dev_dependency(),
        }),
    ),
    behaviour(
        "dev-dependency-tests",
        "unused-tests",
        FrozenOrderedDict.of({
            "packages/ui/package.json": with_unused_dev_dependency(),
        }),
    ),
    behaviour(
        "stale-unused-exception",
        "unused-tests",
        exception("packages/core/src/index.ts", "unused"),
    ),
    behaviour(
        "misformatted-ts",
        "format",
        FrozenOrderedDict.of({TABBED_PATH: TABBED}),
    ),
    behaviour(
        "unsorted-package-json",
        "format",
        FrozenOrderedDict.of({CORE_MANIFEST: unsorted_package()}),
    ),
    behaviour(
        "kinds-of-rule",
        "lint",
        FrozenOrderedDict.of({path: text for path, _, text in KINDS_OF_RULE}),
    ),
    behaviour(
        "strict-booleans",
        "lint",
        FrozenOrderedDict.of({
            "packages/core/src/negated.ts": NEGATED,
            "packages/core/src/negated.test.ts": BOOLEAN_ASSERTIONS,
        }),
    ),
    behaviour(
        "loose-booleans",
        "lint",
        FrozenOrderedDict.of({
            "packages/core/src/negated.ts": NEGATED,
            "packages/core/src/negated.test.ts": BOOLEAN_ASSERTIONS.replace(
                "toBe(true)",
                "toBeTruthy()",
            ).replace("toBe(false)", "toBeFalsy()"),
        }),
    ),
    behaviour(
        "shown-values",
        "lint",
        FrozenOrderedDict.of({
            "packages/core/src/doubled.ts": DOUBLED,
            "packages/core/src/doubled.test.ts": EQUALITY_ASSERTIONS,
        }),
    ),
    behaviour(
        "hidden-values",
        "lint",
        FrozenOrderedDict.of({
            "packages/core/src/doubled.ts": DOUBLED,
            "packages/core/src/doubled.test.ts": EQUALITY_ASSERTIONS.replace(
                "expect(doubled(2)).toBe(4)",
                "expect(doubled(2) === 4).toBe(true)",
            ).replace(
                "expect(doubled(2)).not.toBe(2)",
                "expect(doubled(2) !== 2).toBe(true)",
            ),
        }),
    ),
    behaviour(
        "leading-underscore",
        "lint",
        FrozenOrderedDict.of({
            TAGGED_PATH: TAGGED,
            PRIVATE_PATH: TAGGED.replace("_tag", "_private"),
        }),
    ),
    behaviour(
        "effect-adapters",
        "lint",
        FrozenOrderedDict.of({
            "packages/shell/src/adapted.ts": ADAPTED,
            "packages/shell/src/combined.ts": COMBINED,
            "packages/shell/src/entry.ts": ENTRY_CALL,
        }),
    ),
    behaviour(
        "test-setup-calls",
        "lint",
        FrozenOrderedDict.of_pairs((path, ENTRY_CALL) for path in TEST_CALLS),
    ),
    behaviour(
        "react-plugins",
        "lint",
        FrozenOrderedDict.of({path: text for path, _, text in REACT_PLUGINS}),
    ),
    behaviour(
        "floating-effect",
        "types",
        FrozenOrderedDict.of({FLOATING_PATH: FLOATING}),
    ),
    behaviour(
        "plain-type-error",
        "types",
        FrozenOrderedDict.of({MISTYPED_PATH: MISTYPED}),
    ),
    behaviour("compiler-options-lint", "lint", COMPILER_OPTIONS),
    behaviour("compiler-options-types", "types", COMPILER_OPTIONS),
    behaviour("root-members-lint", "lint", ROOT_MEMBERS),
    behaviour("root-members-types", "types", ROOT_MEMBERS),
    behaviour(
        "async-ban",
        "lint",
        FrozenOrderedDict.of({"packages/core/src/returned.ts": RETURNED}),
    ),
    *(
        behaviour(
            f"excepted-{kind}",
            "lint",
            FrozenOrderedDict.of({
                **exception(EXCEPTED, rule),
                EXCEPTED: text,
                UNEXCEPTED: text,
            }),
        )
        for kind, rule, text in (
            ("plugin", "lint/eslint/no-bitwise", MASKED),
            ("scoped-plugin", "lint/@nkzw/no-instanceof", OWNED),
        )
    ),
    *(
        behaviour(
            f"test-on-{name}",
            "lint",
            FrozenOrderedDict.of({
                TESTED_PATH: TESTED.replace("{name}", name).replace(
                    "{module}",
                    module,
                ),
            }),
        )
        for name, module in (("test", "@effect/vitest"), ("it", "node:test"))
    ),
    *(
        behaviour(
            f"drift-{name}",
            "exceptions",
            FrozenOrderedDict.of({"oxlint.config.ts": config}),
        )
        for name, config in (
            (
                "rule-off",
                EXTENDING.replace("{rules}", '{ "no-bitwise": "off" }'),
            ),
            (
                "not-extending",
                web_fixture("behaviours/behaviours.ts"),
            ),
            (
                "mentions-standard",
                web_fixture("behaviours/behaviours-3.ts"),
            ),
            (
                "unknown-severity",
                EXTENDING.replace("{rules}", '{ "no-bitwise": "mistyped" }'),
            ),
        )
    ),
    behaviour(
        "extra-rule-drift",
        "exceptions",
        extending('{ "no-unreachable-loop": "error" }'),
    ),
    behaviour(
        "extra-rule-lint",
        "lint",
        extending('{ "no-unreachable-loop": "error" }'),
    ),
    behaviour(
        "oxlint-named-exception",
        "lint",
        FrozenOrderedDict.of({
            **exception(HOOKED_PATH, "lint/react-hooks/rules-of-hooks"),
            HOOKED_PATH: HOOKED,
        }),
    ),
    behaviour(
        "bans",
        "lint",
        FrozenOrderedDict.of({
            path: text for path, (_, text) in BANNED.items()
        }),
    ),
    behaviour(
        "effectful",
        "lint",
        FrozenOrderedDict.of_pairs(
            (path, EFFECTFUL) for path in EFFECTFUL_PATHS
        ),
    ),
    behaviour("node-imports", "lint", NODE_IMPORTS),
    behaviour(
        "purity-not-node",
        "lint",
        FrozenOrderedDict.of({
            READ: NODE_IMPORTS.get(READ, "").replace("node:fs", "fs"),
            **exception(READ, "purity:fs"),
        }),
    ),
    behaviour(
        "crossings",
        "lint",
        FrozenOrderedDict.of({
            path: importing(module) for path, module in CROSSINGS.items()
        }),
    ),
    behaviour(
        "local-imports",
        "lint",
        FrozenOrderedDict.of({
            "crossing.ts": (web_fixture("behaviours/behaviours-crossing.ts")),
            "redundant.ts": (web_fixture("behaviours/behaviours-redundant.ts")),
            "parent.ts": (web_fixture("behaviours/behaviours-parent.ts")),
            "allowed.ts": (web_fixture("behaviours/behaviours-allowed.ts")),
            "packages/shell/src/boundary.ts": web_fixture(
                "behaviours/behaviours-boundary.ts"
            ),
            "packages/shell/contract/package.json": (
                '{"name":"@fixture/contract","type":"module","standards":{"layer":"core"}}\n'
            ),
            "packages/shell/contract/src/index.ts": web_fixture(
                "behaviours/behaviours-index.ts"
            ),
        }),
    ),
    behaviour(
        "consumer-restrictions",
        "lint",
        FrozenOrderedDict.of({
            "oxlint.config.ts": PROJECT_IMPORTS,
            f"{FOLDER}/path.ts": importing("./index.ts"),
            f"{FOLDER}/pattern.ts": importing("./private-greeting.ts"),
            f"{FOLDER}/private-greeting.ts": importing("./index.ts"),
            f"{FOLDER}/per-file.ts": importing("./index.ts"),
            f"{FOLDER}/crossing.ts": importing("@fixture/shell"),
            ALLOWED_IMPORT: importing("./index.ts")
            + web_fixture("behaviours/behaviours-5.ts"),
            **exception(ALLOWED_IMPORT, "lint/eslint/no-restricted-imports"),
        }),
    ),
    behaviour(
        "core-allowlist",
        "lint",
        FrozenOrderedDict.of({
            **exception(EXCEPTED, "purity:react"),
            "packages/core/src/hashed.ts": HASHED,
            EXCEPTED: REACTED,
            UNEXCEPTED: REACTED,
        }),
    ),
    behaviour(
        "core-describes-effects",
        "lint",
        FrozenOrderedDict.of({DESCRIBED_PATH: DESCRIBED}),
    ),
    behaviour("core-runs-effects", "lint", RUN_CALLS),
    behaviour(
        "own-subpaths",
        "lint",
        FrozenOrderedDict.of({
            CORE_MANIFEST: BASELINE.get(CORE_MANIFEST, "").replace(
                EXPORTED,
                EXPORTED + IMPORTS,
            ),
            "packages/core/src/internal/greet.ts": (
                web_fixture("behaviours/behaviours-greet.ts")
            ),
            "packages/core/src/named.ts": SUBPATH.replace(
                "{module}",
                "#greet",
            ).replace("{name}", "named"),
            "packages/core/src/subpath.ts": SUBPATH.replace(
                "{module}",
                "#internal/greet.ts",
            ).replace("{name}", "subpath"),
        }),
    ),
    behaviour(
        "ui-bans",
        "lint",
        FrozenOrderedDict.of({
            TOGGLED_PATH: TOGGLED,
            **{path: text for path, (_, text) in UI_BANS.items()},
        }),
    ),
    behaviour(
        "ui-everywhere",
        "lint",
        FrozenOrderedDict.of({
            path: text for path, (_, text) in UI_EVERYWHERE.items()
        }),
    ),
    behaviour(
        "titled",
        "lint",
        FrozenOrderedDict.of({
            **FrozenOrderedDict.of_pairs(
                (path, TITLED) for path in TITLED_PATHS
            ),
            "packages/shell/src/hooked.ts": web_fixture(
                "behaviours/behaviours-hooked.ts"
            ),
        }),
    ),
    behaviour("mount-document-lint", "lint", MOUNT_DOCUMENT),
    behaviour(
        "purity-live",
        "lint",
        FrozenOrderedDict.of({
            PURITY: REACTED,
            **exception(PURITY, "purity:react"),
        }),
    ),
    behaviour(
        "purity-stale",
        "lint",
        FrozenOrderedDict.of({
            PURITY: CLEAN,
            **exception(PURITY, "purity:react"),
        }),
    ),
    behaviour("purity-fixed", "lint", FrozenOrderedDict.of({PURITY: CLEAN})),
    behaviour("local-plugins-lint", "lint", LOCAL_PLUGINS),
    behaviour("local-plugins-drift", "exceptions", LOCAL_PLUGINS),
    behaviour(
        "unused-disable",
        "lint",
        FrozenOrderedDict.of({
            "oxlint.config.ts": (
                web_fixture("behaviours/behaviours-oxlint-config.ts")
            ),
            "packages/core/src/stale.ts": (
                web_fixture("behaviours/behaviours-stale.ts")
            ),
        }),
    ),
    behaviour(
        "untyped-audit",
        "lint",
        FrozenOrderedDict.of({
            ".gitignore": "node_modules/\n",
            ".oxlintrc.json": '{"rules":{"no-bitwise":"unknown"}}',
            FLAGS: web_fixture("behaviours/behaviours-7.ts"),
            **exception(FLAGS, "lint/eslint/no-bitwise"),
        }),
        FrozenList.of(path for path in BASELINE if path != ".gitignore"),
    ),
    behaviour(
        "project-override",
        "lint",
        FrozenOrderedDict.of({
            UI_EXTRA: (web_fixture("behaviours/behaviours-9.ts")),
            "oxlint.config.ts": OVERRIDDEN,
        }),
    ),
    behaviour(
        "browser-global-live",
        "lint",
        FrozenOrderedDict.of({
            UI_EXTRA: web_fixture("behaviours/behaviours-11.ts"),
            **exception(UI_EXTRA, BROWSER_GLOBAL),
        }),
    ),
    behaviour(
        "browser-global-stale",
        "lint",
        FrozenOrderedDict.of({
            UI_EXTRA: web_fixture("behaviours/behaviours-13.ts"),
            **exception(UI_EXTRA, BROWSER_GLOBAL),
        }),
    ),
    behaviour(
        "missing-plugin",
        "exceptions",
        FrozenOrderedDict.of({
            "oxlint.config.ts": MISSING_PLUGIN,
            **exception("oxlint.config.ts", "drift:rules.eslint/no-bitwise"),
        }),
    ),
)
