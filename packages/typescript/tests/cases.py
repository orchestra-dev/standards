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

from tests.web_fixtures import web_fixture

INDEX: Final = "packages/core/src/index.ts"
CASING: Final = "packages/core/src/casing.ts"
PROMISED: Final = "packages/core/src/promised.ts"
MASKED: Final = "packages/core/src/masked.ts"
REACTED: Final = "packages/core/src/reacted.ts"
BANNER: Final = "packages/core/src/banner.tsx"
HEAD: Final = web_fixture("cases/head.ts")
BITWISE: Final = web_fixture("cases/bitwise.ts")
ADDED: Final = web_fixture("cases/added.ts")
REACT_IMPORT: Final = web_fixture("cases/react-import.ts")
EFFECT_IMPORT: Final = web_fixture("cases/effect-import.ts")
LOWER: Final = web_fixture("cases/lower.ts")
LOWERED: Final = web_fixture("cases/lowered.ts")
LOWERED_GREET: Final = web_fixture("cases/lowered-greet.ts")

UNTYPED_BANNER: Final = web_fixture("cases/untyped-banner.tsx")
TYPED_BANNER: Final = web_fixture("cases/typed-banner.tsx")

STATE: Final = "packages/core/src/state.ts"
THROWN: Final = web_fixture("cases/thrown.ts")
FAILED: Final = web_fixture("cases/failed.ts")
WORDS_TEST: Final = "packages/core/src/words.test.ts"
HOOKED_TEST: Final = web_fixture("cases/hooked-test.ts")
HELPED_TEST: Final = web_fixture("cases/helped-test.ts")
TRIED: Final = web_fixture("cases/tried.ts")
CAUGHT: Final = web_fixture("cases/caught.ts")
COUNTER: Final = web_fixture("cases/counter.ts")
CONSTANT: Final = web_fixture("cases/constant.ts")
NAMES: Final = web_fixture("cases/names.ts")
CONSTANT_NAMES: Final = web_fixture("cases/constant-names.ts")
LISTED: Final = web_fixture("cases/listed.ts")
READONLY_LISTED: Final = web_fixture("cases/readonly-listed.ts")
COUNTED: Final = web_fixture("cases/counted.ts")
READONLY_COUNTED: Final = web_fixture("cases/readonly-counted.ts")
PLAIN: Final = web_fixture("cases/plain.ts")
PARSED: Final = web_fixture("cases/parsed.ts")
DECODED: Final = web_fixture("cases/decoded.ts")
RESPONDED: Final = web_fixture("cases/responded.ts")
TEXTED: Final = web_fixture("cases/texted.ts")
HOOKED: Final = web_fixture("cases/hooked.ts")
FRAGMENT: Final = web_fixture("cases/fragment.ts")
LOADED: Final = web_fixture("cases/loaded.ts")
DUMPED: Final = web_fixture("cases/dumped.ts")


RECORDED: Final = Path(__file__).parent / "recorded"
SCANS: Final = FrozenList("ast-grep-0.jsonl", "ast-grep-1.jsonl")
CONFIG: Final = (
    STANDARDS / "packages/typescript/src/standards_typescript/config"
)
EXAMPLE: Final = CONFIG / "fixtures/compliant"
BASELINE: Final = FrozenOrderedDict.of(
    example_files(EXAMPLE)
) | FrozenOrderedDict.of_pairs(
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
        files=FrozenOrderedDict.of_pairs(fixture_files(files)),
        findings=FrozenList.of(findings),
        recorded=recorded(RECORDED, name=record),
        record=record,
    )


CASES: Final = FrozenList(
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
)
