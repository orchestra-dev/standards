from json import dumps
from typing import Final

from checks.base.schema import EMPTY_MAPPING
from standards_testkit.catalogued import Case, fixture_files
from standards_testkit.helpers import decode_json, entry
from standards_testkit.recordings import recorded
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    ReadableMapping,
    ReadableSequence,
)
from std.schema import JsonValue

from tests.cases import BASELINE, EXAMPLE, RECORDED

DEPENDENCIES: Final = FrozenList(("dependencies", "devDependencies"))


INDEX: Final = BASELINE.get("packages/core/src/index.ts", "")


CASING: Final = """export const upper = (text: string): string => text.toUpperCase();

export const lower = (text: string): string => text.toLowerCase();
"""


CASED: Final = """import { describe, expect, it } from "@effect/vitest";
import { lower } from "./casing.ts";

describe(lower, () => {
  it("lowers a name", () => {
    expect.hasAssertions();
    expect(lower("Ada")).toBe("ada");
  });
});
"""


def casing(imported: str, name: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "packages/core/src/casing.ts": CASING,
        "packages/core/src/casing.test.ts": CASED,
        "packages/core/src/index.ts": (
            f'import {{ {imported} }} from "./casing.ts";\n'
            + INDEX.replace("${greeting.name}", f"${{{name}}}")
        ),
    })


HELPER: Final = FrozenOrderedDict.of({
    "packages/core/test/named.ts": 'export const named = "Ada";\n',
})


def piped(manifest: str) -> FrozenOrderedDict[str, str]:
    fields = decode_json(
        (EXAMPLE / manifest).read_text(),
        schema=dict[str, JsonValue],
    )
    keys = FrozenList(fields)
    at = min(keys.index(key) for key in DEPENDENCIES if key in fields)
    piping = FrozenOrderedDict.of({
        **FrozenOrderedDict(FrozenList(fields.items())[:at]),
        "scripts": FrozenOrderedDict.of({
            "pipe": "wasm-pack build ../crates/web"
        }),
        **FrozenOrderedDict(FrozenList(fields.items())[at:]),
    })
    return FrozenOrderedDict.of({
        manifest: f"{dumps(piping, indent=2, default=dict)}\n",
    })


def binary_exception(path: str, binaries: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "exceptions.toml": (
            "[[exception]]\n"
            f'path = "{path}"\n'
            'rule = "unused"\n'
            'reason = "a Rust tool installed outside npm"\n'
            f"binaries = {binaries}\n"
        ),
    })


NAMED: Final = """import { describe, expect, it } from "@effect/vitest";
import { named } from "../test/named.ts";

describe("named", () => {
  it("names Ada", () => {
    expect.hasAssertions();
    expect(named).toBe("Ada");
  });
});
"""


CLI: Final = FrozenOrderedDict.of({
    "src/cli.ts": (
        'import { Effect } from "effect";\n'
        'import { shout } from "./extra.ts";\n'
        "\n"
        'Effect.runSync(Effect.sync(() => shout("Ada")));\n'
    ),
    "src/extra.ts": (
        "export const shout = (text: string): string => text.toUpperCase();\n"
    ),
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
    "packages/core/src/core.ts": (
        "export const kept = 1;\n\nexport const spare = 2;\n"
    ),
    "packages/core/src/generated/api.ts": (
        "export const fresh = 1;\n\nexport const stale = 2;\n"
    ),
    "packages/core/src/index.ts": (
        'export { kept } from "./core.ts";\n'
        'export { fresh } from "./generated/api.ts";\n'
        f"{INDEX}"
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


TABBED: Final = """export const double = (value: number): number => {
\treturn value * 2;
};
"""


def unsorted_package() -> str:
    path = EXAMPLE / "packages/core/package.json"
    lines = path.read_text().splitlines(keepends=True)
    named = next(index for index, line in enumerate(lines) if '"name"' in line)
    private = lines.pop(named + 1)
    assert '"private"' in private
    lines.insert(named, private)
    return "".join(lines)


DEFERRED: Final = """export const defer = (task: () => void): void => {
	queueMicrotask(task);
};
"""


STARTED: Final = """export const start = (load: () => Promise<void>): void => {
	load();
};
"""


MASKED: Final = """export const masked = (left: number, right: number): number => left & right;
"""


TIMED: Final = """export const now = (): number => Date.now();
"""


NEGATED: Final = """export const negated = (value: boolean): boolean => !value;
"""


BOOLEAN_ASSERTIONS: Final = """import { describe, expect, it } from "@effect/vitest";
import { negated } from "./negated.ts";

describe(negated, () => {
  it("negates false", () => {
    expect.hasAssertions();
    expect(negated(false)).toBe(true);
  });

  it("negates true", () => {
    expect.hasAssertions();
    expect(negated(true)).toBe(false);
  });
});
"""


DOUBLED: Final = """export const doubled = (value: number): number => value + value;
"""


EQUALITY_ASSERTIONS: Final = """import { describe, expect, it } from "@effect/vitest";
import { doubled } from "./doubled.ts";

describe(doubled, () => {
  it("doubles two", () => {
    expect.hasAssertions();
    expect(doubled(2)).toBe(4);
  });

  it("changes two", () => {
    expect.hasAssertions();
    expect(doubled(2)).not.toBe(2);
  });
});
"""


TAGGED: Final = """interface Tagged {
  readonly _tag: string;
}

export const tag = (value: Tagged): string => value._tag;
"""


ADAPTED: Final = """import { Effect } from "effect";

export const adapted = (
  load: (name: string) => Promise<string>,
  name: string,
): Effect.Effect<string, string> =>
  Effect.tryPromise({ catch: () => "unloaded", try: () => load(name) });
"""


COMBINED: Final = """import { Effect } from "effect";

const trimmed = (value: string): Effect.Effect<string> =>
  Effect.map(Effect.succeed(value), (text) => text.trim());

const each = (
  values: ReadonlyArray<string>,
): Effect.Effect<ReadonlyArray<string>> =>
  Effect.forEach(values, (value) => Effect.succeed(value.trim()));

export { each, trimmed };
"""


ENTRY_CALL: Final = """import { Effect } from "effect";

Effect.runSync(Effect.void);
"""


HOOKED: Final = """import type { ReactElement } from "react";
import { useState } from "react";

interface Shown {
	readonly shown: boolean;
}

export const Hooked = (props: Shown): ReactElement | undefined => {
	if (props.shown) {
		const [label] = useState("shown");
		return <p>{label}</p>;
	}
	return undefined;
};
"""


PICTURED: Final = """import type { ReactElement } from "react";

const source = "ada.png";

export const Pictured = (): ReactElement => <img src={source} />;
"""


INDEXED: Final = """import type { ReactElement } from "react";

interface Names {
	readonly names: ReadonlyArray<string>;
}

export const Indexed = (props: Names): ReactElement => (
	<ul>
		{props.names.map((name, index) => (
			<li key={index}>{name}</li>
		))}
	</ul>
);
"""


PRESSED: Final = """import type { ReactElement } from "react";

interface Presses {
	readonly onPress: () => void;
}

export const Pressed = (props: Presses): ReactElement => {
	const press = (): void => {
		props.onPress();
	};
	return <button onClick={press} type="button" />;
};
"""


FLOATING: Final = """import { Console } from "effect";

export const start = (): void => {
  Console.log("started");
};
"""


MISTYPED: Final = """export const count: number = "one";
"""


RETURNED: Final = """export const returned = async (
	load: () => Promise<number>,
): Promise<number> => load();
"""


OWNED: Final = """import { Data } from "effect";

class Missing extends Data.TaggedError("Missing")<{
	readonly path: string;
}> {}

export const owned = (value: unknown): boolean => value instanceof Missing;
"""


TESTED: Final = """import { greet } from "./index.ts";
import { expect, {name} } from "{module}";

{name}("greets", () => {
	expect(greet({ name: "Ada" })).toBe("Hello, Ada");
});
"""


EXTENDING: Final = """import standard from "#standards/oxlint";

const config = {
	extends: [standard],
	rules: {rules},
} as const;

export default config;
"""


LAYERS: Final = FrozenList(("core", "shell", "ui"))


AWAITED: Final = """export const awaited = async (load: () => Promise<string>): Promise<string> => {
	const loaded = await load();
	return loaded;
};
"""


PROMISED: Final = """export const promised = (value: string): Promise<string> =>
	new Promise((resolve) => {
		resolve(value);
	});
"""


CHAINED: Final = """export const chained = (load: () => Promise<string>): Promise<string> =>
	load().then((loaded) => loaded.trim());
"""


LOGGED: Final = """export const logged = (text: string): void => {
	console.log(text);
};
"""


BANS: Final = FrozenOrderedDict.of({
    "awaited": ("oxc(no-async-await)", AWAITED),
    "promised": ("promise(avoid-new)", PROMISED),
    "chained": ("eslint(no-restricted-properties)", CHAINED),
    "dated": ("eslint(no-restricted-globals)", TIMED),
    "rolled": (
        "eslint(no-restricted-properties)",
        "export const rolled = (): number => Math.random();\n",
    ),
    "identified": (
        "eslint(no-restricted-globals)",
        "export const identified = (): string => crypto.randomUUID();\n",
    ),
    "timed": (
        "eslint(no-restricted-globals)",
        "export const timed = (): number => performance.now();\n",
    ),
    "logged": ("eslint(no-console)", LOGGED),
})


EFFECTFUL: Final = """import { Clock, Effect, Random } from "effect";

const loaded = (load: () => Promise<string>): Effect.Effect<string, string> =>
	Effect.tryPromise({ catch: () => "unloaded", try: load });
const stamped: Effect.Effect<number> = Clock.currentTimeMillis;
const rolled: Effect.Effect<number> = Random.next;

export { loaded, rolled, stamped };
"""


NODE_IMPORTS: Final = FrozenOrderedDict.of({
    "packages/core/src/read.ts": (
        'import { readFileSync } from "node:fs";\n\n'
        "export const read = (path: string): string =>"
        ' readFileSync(path, "utf8");\n'
    ),
    "paths.config.ts": (
        'import { join } from "node:path";\n\n'
        'export default join("packages", "core");\n'
    ),
    "packages/core/src/tested.test.ts": TESTED.replace("{name}", "it").replace(
        "{module}",
        "node:test",
    ),
})


def importing(module: str) -> str:
    return f'import {{ greet }} from "{module}";\n\nexport const greeting = greet;\n'


CROSSINGS: Final = FrozenOrderedDict.of({
    "packages/core/src/crossing.ts": "@fixture/shell",
    "packages/ui/src/crossing.ts": "@fixture/shell",
    "packages/shell/src/crossing.ts": "@fixture/ui",
})


PROJECT_IMPORTS: Final = """import standard from "#standards/oxlint";

export default {
	extends: [standard],
	overrides: [
		{
			files: ["**/packages/core/src/per-file.ts"],
			rules: {
				"no-restricted-imports": [
					"warn",
					{ paths: ["./index.ts"] },
				],
			},
		},
	],
	rules: {
		"no-restricted-imports": [
			"error",
			{
				paths: ["./index.ts"],
				patterns: [{ group: ["./private-*"] }],
			},
		],
	},
} as const;
"""


DESCRIBED: Final = """import { Context, Effect, Layer } from "effect";

const Greeting = Context.Service<string>("Greeting");

const greeted = Effect.map(Effect.service(Greeting), (text) => `${text}, Ada`);

const english = Layer.succeed(Greeting, "Hello");

export { english, greeted };
"""
RUN_CALLS: Final = FrozenOrderedDict.of({
    "packages/core/src/promised.ts": (
        'import { Effect } from "effect";\n\n'
        'export const named = Effect.runPromise(Effect.succeed("Ada"));\n'
    ),
    "packages/core/src/synced.ts": (
        'import { runSync, succeed } from "effect/Effect";\n\n'
        'export const named = runSync(succeed("Ada"));\n'
    ),
    "packages/core/src/launched.ts": (
        'import { Layer } from "effect";\n\n'
        "export const launched = Layer.launch(Layer.empty);\n"
    ),
})


HASHED: Final = """import { empty } from "effect/HashMap";

export const none = empty<string, number>();
"""


REACTED: Final = """import { version } from "react";

export const reactVersion: string = version;
"""


SUBPATH: Final = """import { greet } from "{module}";

export const {name} = (name: string): string => greet(name);
"""


EXPORTED: Final = '"exports": "./src/index.ts",\n'


IMPORTS: Final = """  "imports": {
    "#greet": "./src/internal/greet.ts",
    "#internal/*": "./src/internal/*"
  },
"""


def component(name: str, imports: str, body: str) -> str:
    return (
        'import type { ReactElement } from "react";\n'
        f"{imports}\n"
        f"export const {name} = (): ReactElement => {body};\n"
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
        component("Windowed", "", "<p>{window.name}</p>"),
    ),
    "packages/ui/src/documented.tsx": (
        "eslint(no-restricted-globals)",
        component("Documented", "", "<p>{document.title}</p>"),
    ),
    "packages/ui/src/stored.tsx": (
        "eslint(no-restricted-globals)",
        component("Stored", "", '<p>{localStorage.getItem("name")}</p>'),
    ),
    "packages/ui/src/reached.tsx": (
        "eslint(no-restricted-properties)",
        component("Reached", "", "<p>{globalThis.document.title}</p>"),
    ),
})


TOGGLED: Final = """import { useCallback, useState } from "react";
import { AsyncResult } from "effect/reactivity";
import type { ReactElement } from "react";
import { greeting } from "./greeting.ts";
import { useAtomValue } from "@effect/atom-react";

export const Toggled = (): ReactElement => {
	const [hidden, setHidden] = useState(false);
	const hide = useCallback(() => {
		setHidden(true);
	}, []);
	return (
		<button hidden={hidden} onClick={hide} type="button">
			{AsyncResult.getOrElse(useAtomValue(greeting), () => "")}
		</button>
	);
};
"""


EVERYWHERE: Final = FrozenOrderedDict.of({
    "fetched.ts": (
        "eslint(no-restricted-globals)",
        'export const fetched = (): Promise<Response> => fetch("/");\n',
    ),
    "waited.ts": (
        "eslint(no-restricted-globals)",
        "export const waited: string = typeof setTimeout;\n",
    ),
    "argued.ts": (
        "eslint(no-restricted-globals)",
        "export const argued = (): string => process.title;\n",
    ),
    "reached.ts": (
        "eslint(no-restricted-properties)",
        'export const reached = (): Promise<Response> =>\n\tglobalThis.fetch("/");\n',
    ),
    "stamped.ts": (
        "eslint(no-restricted-properties)",
        "export const stamped = (): number => globalThis.Date.now();\n",
    ),
})


TITLED: Final = """export const titled = (): string =>
	`${document.title} ${window.name} ${localStorage.length}`;
"""


def behaviour(
    name: str,
    check: str,
    files: ReadableMapping[str, str],
    removed: ReadableSequence[str] = (),
) -> tuple[str, Case]:
    return name, Case(
        rule=check,
        check=check,
        files=FrozenOrderedDict(fixture_files(files)),
        recorded=recorded(RECORDED, name=name),
        record=name,
        removed=FrozenList(removed),
    )


def exception(path: str, rule: str) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "exceptions.toml": entry(path, rule=rule, reason="a fixture"),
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


KINDS_OF_RULE: Final = FrozenList((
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
))
REACT_PLUGINS: Final = FrozenList((
    ("packages/core/src/hooked.tsx", "react-hooks(rules-of-hooks)", HOOKED),
    ("packages/core/src/pictured.tsx", "jsx-a11y(alt-text)", PICTURED),
    ("packages/core/src/indexed.tsx", "react(no-array-index-key)", INDEXED),
    (
        "packages/core/src/pressed.tsx",
        "react-perf(jsx-no-new-function-as-prop)",
        PRESSED,
    ),
))
TAGGED_PATH: Final = "packages/core/src/tagged.ts"
PRIVATE_PATH: Final = "packages/core/src/private.ts"
TEST_CALLS: Final = FrozenList((
    "packages/shell/src/entry.test.ts",
    "packages/shell/test/entry.ts",
))
EXCEPTED: Final = "packages/core/src/excepted.ts"
DESCRIBED_PATH: Final = "packages/core/src/described.ts"
UNEXCEPTED: Final = "packages/core/src/unexcepted.ts"
TESTED_PATH: Final = "packages/core/src/tested.test.ts"
HOOKED_PATH: Final = "packages/core/src/hooked.tsx"
BANNED: Final = FrozenOrderedDict(
    (f"packages/{layer}/src/{name}.ts", (rule, text))
    for layer in LAYERS
    for name, (rule, text) in BANS.items()
)
EFFECTFUL_PATHS: Final = FrozenList(
    f"packages/{layer}/src/effectful.ts" for layer in ("shell", "ui")
)
READ: Final = "packages/core/src/read.ts"
FOLDER: Final = "packages/core/src"
ALLOWED_IMPORT: Final = f"{FOLDER}/allowed.ts"
TOGGLED_PATH: Final = "packages/ui/src/toggled.tsx"
UI_EVERYWHERE: Final = FrozenOrderedDict(
    (f"packages/{layer}/src/{name}", found)
    for layer in ("core", "ui")
    for name, found in EVERYWHERE.items()
)
TITLED_PATHS: Final = FrozenList(
    f"packages/{layer}/src/titled.ts" for layer in ("core", "shell")
)
MAIN: Final = "packages/ui/src/main.tsx"
MOUNT_AGAIN: Final = """import { RegistryProvider } from "@effect/atom-react";
import { Welcome } from "./welcome.tsx";
import { createRoot } from "react-dom/client";

createRoot(document.body).render(
\t<RegistryProvider>
\t\t<Welcome />
\t</RegistryProvider>,
);
"""

MOUNT_DOCUMENT: Final = FrozenOrderedDict.of({
    MAIN: MOUNT_AGAIN.replace(
        "document.body",
        "Date.now() ? document.body : globalThis.document.body",
    )
    + "\nexport const size = globalThis.localStorage.length;\n",
    "packages/ui/src/other.ts": (
        "export const body = document.body ?? globalThis.document.body;\n"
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
    INDEXED_SOURCE: """const present = (values: ReadonlyArray<string>, index: number): boolean =>
  values[index] !== undefined;
const first = (values: ReadonlyArray<string>, index: number): string => values[index];
export { first, present };
""",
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
    SHARED_SOURCE: """type Values = ReadonlyArray<string>;

const shared = (values: Values, index: number): boolean =>
  values[index] !== undefined;

export type { Values };
export { shared };
""",
    INDEXED_SOURCE: """import type { Values } from "#values";

const present = (values: Values, index: number): boolean =>
  values[index] !== undefined;
const first = (values: Values, index: number): string => values[index];

export { first, present };
""",
    SEPARATE_SOURCE: """import type { Values } from "#values";

export const present = (values: Values, index: number): boolean =>
  values[index] !== undefined;
""",
})
PURITY: Final = "packages/core/src/purity.ts"
CLEAN: Final = 'export const version = "42";\n'
LOCAL_ROOT: Final = "packages/core/src"
LOCAL_PATHS: Final = FrozenList(("selected.ts", "ordinary.ts", "ignored.ts"))
LOCAL_PLUGINS: Final = FrozenOrderedDict.of({
    "oxlint.config.ts": """import { config } from "./lint-settings.mjs";
export default config;
""",
    "lint-settings.mjs": """import policy from "#standards/oxlint";
export const config = {
  extends: [policy],
  jsPlugins: ["./local-lint.mjs"],
  overrides: [{
    files: ["packages/core/src/selected.ts", "packages/core/src/ignored.ts"],
    rules: { "local/report": "error" },
  }],
  ignorePatterns: ["packages/core/src/ignored.ts"],
};
""",
    "local-lint.mjs": """export default {
  meta: { name: "local" },
  rules: {
    report: {
      create: (context) => ({
        Program: (node) => context.report({ node, message: "Local lint rule ran." }),
      }),
    },
  },
};
""",
    **{
        f"{LOCAL_ROOT}/{path}": "export const visible = true;\n"
        for path in LOCAL_PATHS
    },
})
FLAGS: Final = "src/flags.mjs"
UI_EXTRA: Final = "packages/ui/src/extra.ts"
OVERRIDDEN: Final = """import shared from "#standards/oxlint";

export default {
  extends: [shared],
  overrides: [
    { files: ["packages/ui/src/extra.ts"], rules: {
      "no-restricted-globals": ["error", { message: "Old project ban.", name: "console" }],
    } },
    { files: ["packages/ui/src/extra.ts"], rules: {
      "no-restricted-globals": ["error", { message: "Current project ban.", name: "console" }],
      "no-restricted-properties": ["error", {
        message: "Project property ban.", object: "globalThis", property: "console",
      }],
    } },
  ],
};
"""
BROWSER_GLOBAL: Final = "lint/eslint/no-restricted-globals"
MISSING_PLUGIN: Final = """import shared from "#standards/oxlint";

export default {
  extends: [shared],
  jsPlugins: ["./missing-plugin.mjs"],
  rules: { "no-bitwise": "warn" },
};
"""
TABBED_PATH: Final = "packages/core/src/tabbed.ts"
CORE_MANIFEST: Final = "packages/core/package.json"
MISTYPED_PATH: Final = "packages/core/src/mistyped.ts"
FLOATING_PATH: Final = "packages/shell/src/floating.ts"


BEHAVIOURS: Final = FrozenOrderedDict((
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
        EMPTY_MAPPING,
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
                    "entry": FrozenList(("src/cli.ts!",)),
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
            "packages/ui/src/Dead.vue": "<template><p>dead</p></template>\n",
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
        FrozenOrderedDict((path, ENTRY_CALL) for path in TEST_CALLS),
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
                'export default { rules: { "no-bitwise": "error" } };\n',
            ),
            (
                "mentions-standard",
                """import standard from "#standards/oxlint";
const different = { extends: [standard] };
export default { rules: different.extends[0].rules };
""",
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
        FrozenOrderedDict((path, EFFECTFUL) for path in EFFECTFUL_PATHS),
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
            "crossing.ts": (
                'import { shellValue } from "./packages/shell/src/boundary.ts";\n'
                "\nexport const value = shellValue + shellValue;\n"
            ),
            "redundant.ts": (
                'import { shellValue } from "././packages/shell/src/boundary.ts";\n'
                "\nexport const value = shellValue + shellValue;\n"
            ),
            "parent.ts": (
                'import { shellValue } from "./packages/core/../shell/src/boundary.ts";\n'
                "\nexport const value = shellValue + shellValue;\n"
            ),
            "allowed.ts": (
                'import { contract } from "./packages/shell/contract/src/index.ts";\n'
                "\nexport const value = contract + contract;\n"
            ),
            "packages/shell/src/boundary.ts": 'export const shellValue = "shell";\n',
            "packages/shell/contract/package.json": (
                '{"name":"@fixture/contract","type":"module","standards":{"layer":"core"}}\n'
            ),
            "packages/shell/contract/src/index.ts": 'export const contract = "core";\n',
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
            + 'import "@fixture/shell";\n',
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
                "export const greet = (name: string): string => `Hi, ${name}`;\n"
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
            **FrozenOrderedDict((path, TITLED) for path in TITLED_PATHS),
            "packages/shell/src/hooked.ts": 'export { useEffect } from "react";\n',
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
                'import shared from "#standards/oxlint";\n'
                'export default { extends: [shared], options: { reportUnusedDisableDirectives: "off" } };\n'
            ),
            "packages/core/src/stale.ts": (
                "// oxlint-disable-next-line no-bitwise\nexport const visible = true;\n"
            ),
        }),
    ),
    behaviour(
        "untyped-audit",
        "lint",
        FrozenOrderedDict.of({
            ".gitignore": "node_modules/\n",
            ".oxlintrc.json": '{"rules":{"no-bitwise":"unknown"}}',
            FLAGS: "export const flags = (left, right) => left | right;\n",
            **exception(FLAGS, "lint/eslint/no-bitwise"),
        }),
        FrozenList(path for path in BASELINE if path != ".gitignore"),
    ),
    behaviour(
        "project-override",
        "lint",
        FrozenOrderedDict.of({
            UI_EXTRA: (
                "export const read = (): string => "
                "console.constructor.name + document.title + "
                "globalThis.console.constructor.name;\n"
            ),
            "oxlint.config.ts": OVERRIDDEN,
        }),
    ),
    behaviour(
        "browser-global-live",
        "lint",
        FrozenOrderedDict.of({
            UI_EXTRA: "export const title = (): string => document.title;\n",
            **exception(UI_EXTRA, BROWSER_GLOBAL),
        }),
    ),
    behaviour(
        "browser-global-stale",
        "lint",
        FrozenOrderedDict.of({
            UI_EXTRA: 'export const title = (): string => "Fixture";\n',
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
))
