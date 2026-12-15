from enum import Enum
from json import dumps
from pathlib import PurePosixPath
from typing import Final

from standards_testkit.catalogued import Case, Found, Recorded, fixture_files
from std.collections import FrozenList, FrozenOrderedDict, ReadableMapping

from tests.scip_index import document, occurrence, sized

type Json = FrozenOrderedDict[str, object]

ROOT: Final = "/work"
LIBRARY: Final = "core/src/lib.rs"
APP: Final = "app/src/main.rs"
NO_STD: Final = "#![no_std]\n"
INEQUALITY: Final = (
    "fn check(left: u8, right: u8) {\n    assert!(left != right);\n}\n"
)
SHOWN: Final = (
    "fn check(left: u8, right: u8) {\n    assert_ne!(left, right);\n}\n"
)
FLAG: Final = "fn on() -> bool {\n    true\n}\n"
CONSTANT: Final = "const ON: bool = true;\n"
UNCALLED: Final = "fn main() {}\n"
CALLED: Final = "fn main() {\n    core::tally();\n}\n"
TALLY: Final = "lib/tally()."
RUSTDOC: Final = "rustdoc.json"
METADATA_JSON: Final = "metadata.json"
DIAGNOSTICS: Final = "core.jsonl"
LINT: Final = "lint.jsonl"
JUNIT: Final = "test.junit.xml"
INDEX: Final = "index.scip"
SCAN: Final = "ast-grep.jsonl"


def json(value: Json) -> str:
    return dumps(value, default=dict)


def package(name: str, kind: str, source: str) -> Json:
    return FrozenOrderedDict.of({
        "name": name,
        "manifest_path": f"{ROOT}/{name}/Cargo.toml",
        "targets": FrozenList((
            FrozenOrderedDict.of({
                "name": name,
                "kind": FrozenList((kind,)),
                "src_path": f"{ROOT}/{source}",
            }),
        )),
    })


METADATA: Final = json(
    FrozenOrderedDict.of({
        "workspace_root": ROOT,
        "packages": FrozenList((
            package("core", "lib", LIBRARY),
            package("app", "bin", APP),
        )),
    }),
)


def diagnostic(message: str, *, code: str, file: str, line: int) -> str:
    return json(
        FrozenOrderedDict.of({
            "reason": "compiler-message",
            "target": FrozenOrderedDict.of({"src_path": f"{ROOT}/{LIBRARY}"}),
            "message": FrozenOrderedDict.of({
                "level": "warning",
                "message": message,
                "code": FrozenOrderedDict.of({"code": code}),
                "spans": FrozenList((
                    FrozenOrderedDict.of({
                        "file_name": file,
                        "line_start": line,
                        "is_primary": True,
                    }),
                )),
            }),
        }),
    )


BOXED: Final = diagnostic(
    "use of a disallowed type `alloc::boxed::Box`",
    code="clippy::disallowed_types",
    file=LIBRARY,
    line=3,
)
SHADOWED: Final = diagnostic(
    "`size` shadows a previous, unrelated binding",
    code="clippy::shadow_unrelated",
    file=f"{ROOT}/{LIBRARY}",
    line=4,
)


class FunctionKind(Enum):
    SYNC = "sync"
    ASYNC = "async"


def rustdoc(*, kind: FunctionKind) -> str:
    function = FrozenOrderedDict.of({
        "sig": FrozenOrderedDict.of({"inputs": FrozenList(), "output": None}),
        "generics": FrozenOrderedDict.of({
            "params": FrozenList(),
            "where_predicates": FrozenList(),
        }),
        "header": FrozenOrderedDict.of({
            "is_async": kind is FunctionKind.ASYNC
        }),
    })
    tally = FrozenOrderedDict.of({
        "crate_id": 0,
        "name": "tally",
        "visibility": "public",
        "span": FrozenOrderedDict.of({
            "filename": LIBRARY,
            "begin": FrozenList((3, 1)),
            "end": FrozenList((3, 20)),
        }),
        "inner": FrozenOrderedDict.of({"function": function}),
    })
    return json(
        FrozenOrderedDict.of({
            "format_version": 61,
            "index": FrozenOrderedDict.of({"1": tally}),
            "paths": FrozenOrderedDict[str, object](),
        }),
    )


DATA_ONLY: Final = rustdoc(kind=FunctionKind.SYNC)


def junit(outcome: str) -> str:
    return (
        '<testsuites><testsuite name="core">'
        f'<testcase name="counts">{outcome}</testcase>'
        "</testsuite></testsuites>"
    )


def symbol(descriptors: str) -> str:
    return f"rust-analyzer cargo core 0.1.0 {descriptors}"


def scip(*uses: str) -> str:
    defined = document(LIBRARY, occurrence(2, 7, symbol(TALLY), 1))
    used = document(
        APP,
        *(occurrence(1, 10, symbol(descriptors)) for descriptors in uses),
    )
    return (sized(2, defined) + sized(2, used)).hex()


def scanned(rule: str) -> str:
    place = FrozenOrderedDict.of({
        "byteOffset": FrozenOrderedDict.of({"start": 22, "end": 26}),
        "start": FrozenOrderedDict.of({"line": 1, "column": 4}),
        "end": FrozenOrderedDict.of({"line": 1, "column": 8}),
    })
    return json(
        FrozenOrderedDict.of({
            "text": "true",
            "range": place,
            "file": LIBRARY,
            "lines": "    true",
            "language": "Rust",
            "ruleId": rule,
            "severity": "error",
            "note": "name it as a `const` initializer",
            "message": "`true` or `false` stands here as a bare flag",
            "labels": FrozenList(),
        }),
    )


def case(
    rule: str,
    check: str,
    files: ReadableMapping[str, str],
    recorded: ReadableMapping[str, str],
    *findings: Found,
) -> Case:
    return Case(
        rule=rule,
        check=check,
        files=FrozenOrderedDict(fixture_files(files)),
        findings=FrozenList(findings),
        recorded=FrozenOrderedDict(
            (name, Recorded(output=output)) for name, output in recorded.items()
        ),
    )


def library(text: str = NO_STD) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({LIBRARY: text})


def project(app: str) -> FrozenOrderedDict[str, str]:
    return library() | FrozenOrderedDict.of({APP: app})


NO_OUTPUT: Final = FrozenOrderedDict[str, str]()
CASES: Final = FrozenList((
    case(
        "api",
        "api",
        library(),
        FrozenOrderedDict.of({RUSTDOC: rustdoc(kind=FunctionKind.ASYNC)}),
        Found(rule="api", path=PurePosixPath(LIBRARY), line=3),
    ),
    case("api", "api", library(), FrozenOrderedDict.of({RUSTDOC: DATA_ONLY})),
    case(
        "box",
        "core",
        library(),
        FrozenOrderedDict.of({METADATA_JSON: METADATA, DIAGNOSTICS: BOXED}),
        Found(rule="box", path=PurePosixPath(LIBRARY), line=3),
    ),
    case(
        "box",
        "core",
        library(),
        FrozenOrderedDict.of({METADATA_JSON: METADATA, DIAGNOSTICS: ""}),
    ),
    case(
        "assert-comparison",
        "exceptions",
        library(INEQUALITY),
        NO_OUTPUT,
        Found(rule="assert-comparison", path=PurePosixPath(LIBRARY), line=2),
    ),
    case("assert-comparison", "exceptions", library(SHOWN), NO_OUTPUT),
    case(
        "clippy::shadow_unrelated",
        "lint",
        library(),
        FrozenOrderedDict.of({LINT: SHADOWED}),
        Found(
            rule="clippy::shadow_unrelated",
            path=PurePosixPath(LIBRARY),
            line=4,
        ),
    ),
    case(
        "clippy::shadow_unrelated",
        "lint",
        library(),
        FrozenOrderedDict.of({LINT: ""}),
    ),
    case(
        "flaky",
        "test",
        library(),
        FrozenOrderedDict.of({JUNIT: junit('<flakyFailure message="once"/>')}),
        Found(rule="nextest:flaky"),
    ),
    case("flaky", "test", library(), FrozenOrderedDict.of({JUNIT: junit("")})),
    case(
        "unused-public:tally",
        "unused-public",
        project(UNCALLED),
        FrozenOrderedDict.of({
            METADATA_JSON: METADATA,
            RUSTDOC: DATA_ONLY,
            INDEX: scip(),
        }),
        Found(rule="unused-public:tally", path=PurePosixPath(LIBRARY), line=3),
    ),
    case(
        "unused-public:tally",
        "unused-public",
        project(CALLED),
        FrozenOrderedDict.of({
            METADATA_JSON: METADATA,
            RUSTDOC: DATA_ONLY,
            INDEX: scip(TALLY),
        }),
    ),
    case(
        "bool-literal",
        "rules",
        library(FLAG),
        FrozenOrderedDict.of({SCAN: scanned("bool-literal")}),
        Found(rule="bool-literal", path=PurePosixPath(LIBRARY), line=2),
    ),
    case(
        "bool-literal",
        "rules",
        library(CONSTANT),
        FrozenOrderedDict.of({SCAN: ""}),
    ),
))
