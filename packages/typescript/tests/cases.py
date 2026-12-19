from pathlib import Path, PurePosixPath
from typing import Final

from standards_testkit.cases import example_files
from standards_testkit.catalogued import Case, Found, fixture_files
from standards_testkit.helpers import STANDARDS
from standards_testkit.recorded import overlaid
from standards_testkit.recordings import recorded
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)

INDEX: Final = "packages/core/src/index.ts"
CASING: Final = "packages/core/src/casing.ts"
PROMISED: Final = "packages/core/src/promised.ts"
MASKED: Final = "packages/core/src/masked.ts"
REACTED: Final = "packages/core/src/reacted.ts"
BANNER: Final = "packages/core/src/banner.tsx"
HEAD: Final = """\
import { Schema } from "effect";

const Greeting = Schema.Struct({ name: Schema.String });

type Greeting = typeof Greeting.Type;

const GreetingJson = Schema.fromJsonString(Greeting);
"""
BITWISE: Final = """\
export const masked = (left: number, right: number): number => left & right;
"""
ADDED: Final = """\
export const masked = (left: number, right: number): number => left + right;
"""
REACT_IMPORT: Final = """\
import { version } from "react";

export const reactVersion: string = version;
"""
EFFECT_IMPORT: Final = """\
import { Schema } from "effect";

export const Name = Schema.String;
"""
LOWER: Final = """\
const lower = (name: string): string => name.toLowerCase();

export { lower };
"""
LOWERED: Final = """\
import { lower } from "./casing.ts";
"""
LOWERED_GREET: Final = """
const greet = (greeting: Greeting): string => `Hello, ${lower(greeting.name)}`;

export { Greeting, GreetingJson, greet };
"""

UNTYPED_BANNER: Final = """\
import { Schema } from "effect";

export const Title = Schema.Any;

export const Banner = () => <h1>Hello</h1>;
"""
TYPED_BANNER: Final = """\
import { Schema } from "effect";

export const Title = Schema.String;

export const Banner = () => <h1>Hello</h1>;
"""

STATE: Final = "packages/core/src/state.ts"
THROWN: Final = """\
export const thrown = (reason: string): never => {
\tthrow new Error(reason);
};
"""
FAILED: Final = """\
import { Data, Effect } from "effect";

export class Failed extends Data.TaggedError("Failed")<{
\treadonly reason: string;
}> {}

export const failed = (reason: string): Effect.Effect<never, Failed> =>
\tEffect.fail(new Failed({ reason }));
"""
WORDS_TEST: Final = "packages/core/src/words.test.ts"
HOOKED_TEST: Final = """\
import { beforeEach, describe, expect, it } from "@effect/vitest";

describe("counted", () => {
\tbeforeEach(() => {
\t\texpect.hasAssertions();
\t});

\tit("counts words", () => {
\t\texpect("a b".split(" ")).toHaveLength(2);
\t});
});
"""
HELPED_TEST: Final = """\
import { describe, expect, it } from "@effect/vitest";

const words = (): ReadonlyArray<string> => "a b".split(" ");

describe("counted", () => {
\tit("counts words", () => {
\t\texpect.hasAssertions();
\t\texpect(words()).toHaveLength(2);
\t});
});
"""
TRIED: Final = """\
export const tried = (run: () => string, fallback: string): string => {
\ttry {
\t\treturn run();
\t} catch {
\t\treturn fallback;
\t}
};
"""
CAUGHT: Final = """\
import { Effect } from "effect";

export const caught = (run: () => string): Effect.Effect<string> =>
\tEffect.try({ catch: () => "failed", try: run }).pipe(
\t\tEffect.catch(() => Effect.succeed("fallback")),
\t);
"""
COUNTER: Final = """\
let count = 0;

export const bump = (): number => count + 1;
"""
CONSTANT: Final = """\
const count = 0;

export const bump = (): number => count + 1;
"""
NAMES: Final = """\
export const names = ["Ada"];
"""
CONSTANT_NAMES: Final = """\
export const names = ["Ada"] as const;
"""
LISTED: Final = """\
export const first = (names: string[]): string | undefined => names[0];
"""
READONLY_LISTED: Final = """\
export const first = (names: readonly string[]): string | undefined => names[0];
"""
COUNTED: Final = """\
export interface Counted {
\tcount: number;
}
"""
READONLY_COUNTED: Final = """\
export interface Counted {
\treadonly count: number;
}
"""
PLAIN: Final = "export class Greeter {}\n"
PARSED: Final = (
    "export const parsed = (text: string): unknown => JSON.parse(text);\n"
)
DECODED: Final = """\
import { Schema } from "effect";

export const decoded = Schema.decodeUnknownSync(Schema.fromJsonString(Schema.String));
"""
RESPONDED: Final = (
    "export const read = (response: Response) => response.json();\n"
)
TEXTED: Final = "export const read = (response: Response) => response.text();\n"
HOOKED: Final = (
    'import React from "react";\n\nexport const hook = React.useEffect;\n'
)
FRAGMENT: Final = (
    'import React from "react";\n\nexport const fragment = React.Fragment;\n'
)
LOADED: Final = 'import { load } from "js-yaml";\n\nexport { load };\n'
DUMPED: Final = 'import { dump } from "js-yaml";\n\nexport { dump };\n'


RECORDED: Final = Path(__file__).parent / "recorded"
SCANS: Final = FrozenList(("ast-grep-0.jsonl", "ast-grep-1.jsonl"))
CONFIG: Final = (
    STANDARDS / "packages/typescript/src/standards_typescript/config"
)
EXAMPLE: Final = CONFIG / "fixtures/compliant"
BASELINE: Final = FrozenOrderedDict.of(
    example_files(EXAMPLE)
) | FrozenOrderedDict(
    (name, (CONFIG / name).read_text(encoding="utf-8"))
    for name in ("stryker.config.json", "tsconfig.base.json")
)


def laid(case: Case) -> OrderedMapping[str, str]:
    return overlaid(BASELINE, files=case.sources(), removed=case.removed)


def case(
    rule: str,
    check: str,
    files: OrderedMapping[str, str],
    record: str = "",
    *findings: Found,
) -> Case:
    return Case(
        rule=rule,
        check=check,
        files=FrozenOrderedDict(fixture_files(files)),
        findings=FrozenList(findings),
        recorded=recorded(RECORDED, name=record),
        record=record,
    )


CASES: Final = FrozenList((
    case(
        "lint/eslint/no-bitwise",
        "lint",
        FrozenOrderedDict.of({MASKED: BITWISE}),
        "bitwise",
        Found(rule="eslint(no-bitwise)", path=PurePosixPath(MASKED), line=1),
    ),
    case(
        "lint/eslint/no-bitwise",
        "lint",
        FrozenOrderedDict.of({MASKED: ADDED}),
        "added",
    ),
    case(
        "purity:react",
        "lint",
        FrozenOrderedDict.of({REACTED: REACT_IMPORT}),
        "react",
        Found(
            rule="eslint(no-restricted-imports)",
            path=PurePosixPath(REACTED),
            line=1,
        ),
    ),
    case(
        "purity:react",
        "lint",
        FrozenOrderedDict.of({REACTED: EFFECT_IMPORT}),
        "effect",
    ),
    case(
        "schema-any",
        "rules",
        FrozenOrderedDict.of({BANNER: UNTYPED_BANNER}),
        "schema-any",
        Found(rule="schema-any", path=PurePosixPath(BANNER), line=3),
    ),
    case(
        "schema-any",
        "rules",
        FrozenOrderedDict.of({BANNER: TYPED_BANNER}),
        "typed-banner",
    ),
    case(
        "throw",
        "rules",
        FrozenOrderedDict.of({STATE: THROWN}),
        "throw",
        Found(rule="throw", path=PurePosixPath(STATE), line=2),
    ),
    case("throw", "rules", FrozenOrderedDict.of({STATE: FAILED}), "failed"),
    case(
        "try-catch",
        "rules",
        FrozenOrderedDict.of({STATE: TRIED}),
        "try-catch",
        Found(rule="try-catch", path=PurePosixPath(STATE), line=2),
    ),
    case("try-catch", "rules", FrozenOrderedDict.of({STATE: CAUGHT}), "caught"),
    case(
        "setup-from-helpers",
        "rules",
        FrozenOrderedDict.of({WORDS_TEST: HOOKED_TEST}),
        "setup-hook",
        Found(
            rule="setup-from-helpers",
            path=PurePosixPath(WORDS_TEST),
            line=4,
        ),
    ),
    case(
        "setup-from-helpers",
        "rules",
        FrozenOrderedDict.of({WORDS_TEST: HELPED_TEST}),
        "setup-helper",
    ),
    case(
        "module-binding",
        "rules",
        FrozenOrderedDict.of({STATE: COUNTER}),
        "module-binding",
        Found(rule="module-binding", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "module-binding",
        "rules",
        FrozenOrderedDict.of({STATE: CONSTANT}),
        "constant",
    ),
    case(
        "module-collection",
        "rules",
        FrozenOrderedDict.of({STATE: NAMES}),
        "module-collection",
        Found(rule="module-collection", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "module-collection",
        "rules",
        FrozenOrderedDict.of({STATE: CONSTANT_NAMES}),
        "constant-names",
    ),
    case(
        "readonly-types",
        "rules",
        FrozenOrderedDict.of({STATE: LISTED}),
        "readonly-types",
        Found(rule="readonly-types", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "readonly-types",
        "rules",
        FrozenOrderedDict.of({STATE: READONLY_LISTED}),
        "readonly-listed",
    ),
    case(
        "readonly-members",
        "rules",
        FrozenOrderedDict.of({STATE: COUNTED}),
        "readonly-members",
        Found(rule="readonly-members", path=PurePosixPath(STATE), line=2),
    ),
    case(
        "readonly-members",
        "rules",
        FrozenOrderedDict.of({STATE: READONLY_COUNTED}),
        "readonly-counted",
    ),
    case(
        "plain-class",
        "rules",
        FrozenOrderedDict.of({STATE: PLAIN}),
        "plain-class",
        Found(rule="plain-class", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "plain-class",
        "rules",
        FrozenOrderedDict.of({STATE: FAILED}),
        "tagged-class",
    ),
    case(
        "json-parse",
        "rules",
        FrozenOrderedDict.of({STATE: PARSED}),
        "json-parse",
        Found(rule="json-parse", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "json-parse",
        "rules",
        FrozenOrderedDict.of({STATE: DECODED}),
        "decoded-json",
    ),
    case(
        "response-json",
        "rules",
        FrozenOrderedDict.of({STATE: RESPONDED}),
        "response-json",
        Found(rule="response-json", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "response-json",
        "rules",
        FrozenOrderedDict.of({STATE: TEXTED}),
        "response-text",
    ),
    case(
        "react-effect-hook",
        "rules",
        FrozenOrderedDict.of({STATE: HOOKED}),
        "react-effect-hook",
        Found(rule="react-effect-hook", path=PurePosixPath(STATE), line=3),
    ),
    case(
        "react-effect-hook",
        "rules",
        FrozenOrderedDict.of({STATE: FRAGMENT}),
        "react-fragment",
    ),
    case(
        "untyped-parser",
        "rules",
        FrozenOrderedDict.of({STATE: LOADED}),
        "untyped-parser",
        Found(rule="untyped-parser", path=PurePosixPath(STATE), line=1),
    ),
    case(
        "untyped-parser",
        "rules",
        FrozenOrderedDict.of({STATE: DUMPED}),
        "yaml-dump",
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({CASING: LOWER}),
        "lower",
        Found(rule="knip/files", path=PurePosixPath(CASING)),
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({
            CASING: LOWER,
            INDEX: LOWERED + HEAD + LOWERED_GREET,
        }),
        "lowered",
    ),
))
