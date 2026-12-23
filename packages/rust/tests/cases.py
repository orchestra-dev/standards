from enum import Enum
from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from standards_testkit.catalogued import Case, Found, Recorded, fixture_files
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from tests.scip_index import document, occurrence, sized
from tests.serde_samples import CANNON, CODEC, FIXTURE, OTHER, WIRE_ENUM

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
CHOICE: Final = "const STATE: State = State::On;\n"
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
    tally = symbol(TALLY)
    defined = document(PurePosixPath(LIBRARY), occurrence(2, 7, tally, 1))
    used = document(
        PurePosixPath(APP),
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
            "note": "name the states in an enum and use the case directly",
            "message": "`true` or `false` stands here as a bare flag",
            "labels": FrozenList(),
        }),
    )


def case(
    rule: str,
    check: str,
    files: OrderedMapping[str, str],
    recorded: OrderedMapping[str, str],
    *findings: Found,
) -> Case:
    return Case(
        rule=rule,
        check=check,
        files=FrozenOrderedDict(fixture_files(files)),
        findings=FrozenList(findings),
        recorded=FrozenOrderedDict(
            (name, Recorded(text=output, status=0))
            for name, output in recorded.items()
        ),
    )


def library(text: str = NO_STD) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({LIBRARY: text})


def project(app: str) -> FrozenOrderedDict[str, str]:
    return library() | FrozenOrderedDict.of({APP: app})


LOCAL_PROFILE: Final = """\
use proptest::prelude::{proptest, ProptestConfig as Profile};

proptest! {
    #![proptest_config(Profile {
        cases: 42,
        rng_seed: proptest::test_runner::RngSeed::Fixed(1),
        ..Profile::default()
    })]
    #[test]
    fn refuses_override(value in 0_u8..100) {
        prop_assert!(value < 100);
    }
}
"""

NATIVE_ENTROPY: Final = """\
use std::time::SystemTime as Wall;
fn production() { let _ = Wall::now(); }
#[test]
fn native() { let _ = Wall::now(); }
#[cfg(all(test, feature = "feature"))]
fn helper() {
    use rand::random as draw;
    let _ = draw::<u8>();
}
"""

PROPERTY_ENTROPY: Final = """\
use uuid::Uuid;
fn helper() { assert_eq!(Uuid::new_v4(), expected()); }
proptest::proptest! {
    #[test]
    fn property(value in Just(rand::random::<u8>())) {
        let _ = rand::random::<u8>();
    }
}
"""

FIXED_TEST_INPUTS: Final = """\
use proptest::prelude::*;
use uuid::Uuid;

struct FakeClock;
impl FakeClock { fn now(&self) -> u64 { 1 } }
fn random() -> u8 { 4 }
struct Config { cases: u32 }

#[test]
fn examples() {
    let _ = Uuid::from_u128(1);
    let clock = FakeClock;
    let _ = clock.now();
    let _ = random();
    let _ = rand::rngs::StdRng::seed_from_u64(5);
    let _ = Config { cases: 2 };
}

proptest! {
    #![proptest_config(ProptestConfig {
        max_shrink_iters: 100,
        ..ProptestConfig::default()
    })]
    #[test]
    fn property(value in 0_u8..100) {
        prop_assert!(value < 100);
    }
}
"""

DETACHED_TEST_HELPERS: Final = """\
use proptest::prelude::ProptestConfig;

fn local_override() {
    let mut config: ProptestConfig = Default::default();
    config.cases = 30;
    let mut config = LocalConfig { cases: 3 };
    config.cases = 31;
}

fn seed() -> u64 { getrandom::u64().unwrap() }
"""

PROPERTY_TEST: Final = "tests/property.rs"
UNIT_HELPERS: Final = "src/fleet/tests.rs"
PROFILE_OVERRIDE: Final = "proptest-profile-override"
NONDETERMINISTIC_INPUT: Final = "nondeterministic-test-input"

NO_OUTPUT: Final = FrozenOrderedDict[str, str]()
RESOLVED: Final = "resolved"


def compiled_pair(rule: str, *, before: str, after: str) -> Iterator[Case]:
    yield case(
        rule,
        RESOLVED,
        library(before),
        NO_OUTPUT,
        Found(rule=rule, path=PurePosixPath(LIBRARY), line=1),
    )
    yield case(rule, RESOLVED, library(after), NO_OUTPUT)


CASES: Final = FrozenList((
    *compiled_pair(
        "bounded-truncation",
        before="impl Batch { pub fn gather(xs: Vec<u8>) -> Self { Self(xs.into_iter().take(4).collect()) }\nfn new(xs: Vec<u8>) -> Option<Self> { if xs.len() > 4 { None } else { Some(Self(xs)) } } }\npub struct Batch(Vec<u8>);",
        after="impl Batch { pub fn gather(xs: Vec<u8>) -> Option<Self> { Self::new(xs) }\nfn new(xs: Vec<u8>) -> Option<Self> { if xs.len() > 4 { None } else { Some(Self(xs)) } } }\npub struct Batch(Vec<u8>);",
    ),
    *compiled_pair(
        "threshold-order",
        before="pub fn select(n: u8) { let _ = BANDS.iter().find(|b| n < b.0); }\nstruct Band(u8);\nconst BANDS: [Band; 2] = [Band(8), Band(4)];",
        after="pub fn select(n: u8) { let _ = BANDS.iter().find(|b| n < b.0); }\nstruct Band(u8);\nconst BANDS: [Band; 2] = [Band(4), Band(8)];",
    ),
    *compiled_pair(
        "constant-fallback",
        before="pub const HOLD: Frames = match Frames::new(0) { Some(n) => n, None => Frames::MIN };\nuse core::num::NonZeroU16 as Frames;",
        after="pub const HOLD: Frames = Frames::MIN;\nuse core::num::NonZeroU16 as Frames;",
    ),
    *compiled_pair(
        "exhaustive-traversal",
        before="pub const ALL: [Key; 2] = [Key::A, Key::A];\npub enum Key { A, B }",
        after="pub const ALL: [Key; 2] = [Key::B, Key::A];\npub enum Key { A, B }",
    ),
    *compiled_pair(
        "explicit-mapping",
        before="pub fn pace(n: Load) -> Pace { Pace::ALL.get(usize::from(n.get())).copied().unwrap_or(Pace::Walk) }\nstruct Load(u8); impl Load { fn get(self) -> u8 { self.0 } } #[derive(Clone, Copy)] enum Pace { Rest, Walk } impl Pace { const ALL: [Self; 2] = [Self::Rest, Self::Walk]; }",
        after="pub fn pace(n: Load) -> Pace { match n.get() { 0 => Pace::Rest, _ => Pace::Walk } }\nstruct Load(u8); impl Load { fn get(self) -> u8 { self.0 } } enum Pace { Rest, Walk }",
    ),
    *compiled_pair(
        "shared-payload",
        before="pub fn wait(s: Step) -> u8 { match s { Step::Send { n } | Step::Hold { n } => if matches!(s, Step::Hold { .. }) { n } else { 0 } } }\nenum Step { Send { n: u8 }, Hold { n: u8 } }",
        after="pub fn wait(s: Step) -> u8 { match s.mode { Mode::Hold => s.n, Mode::Send => 0 } }\nstruct Step { n: u8, mode: Mode } enum Mode { Send, Hold }",
    ),
    *compiled_pair(
        "select-before-call",
        before="pub fn append(out: &mut Vec<u8>, tag: u8) { match tag { 0 => out.push(10), _ => out.push(20) } }",
        after="pub fn append(out: &mut Vec<u8>, tag: u8) { let value = match tag { 0 => 10, _ => 20 }; out.push(value); }",
    ),
    *compiled_pair(
        "tuple-arguments",
        before="pub fn draw(a: u8, b: u8, c: u8, at: (u8, u8)) {}",
        after="pub struct Point { x: u8, y: u8 } pub fn draw(a: u8, b: u8, c: u8, at: Point) {}",
    ),
    *compiled_pair(
        "bool-storage",
        before="pub fn store(value: bool) { let _stored = [value]; }",
        after="pub fn test_value(value: bool) -> bool { value }",
    ),
    *compiled_pair(
        "discarded-result-error",
        before="pub fn store(value: Result<u8, u8>) -> u8 { value.unwrap_or_default() }",
        after="pub fn store(value: Result<u8, u8>) -> Result<u8, u8> { Ok(value?) }",
    ),
    *compiled_pair(
        "numeric-choice",
        before="pub fn store(flag: bool) { struct Reading { field: i64 } let _reading = Reading { field: i64::from(flag) }; }",
        after="pub fn store(items: &[u8]) { struct Reading { field: usize } let _reading = Reading { field: items.len() }; }",
    ),
    *compiled_pair(
        "core-host-capability",
        before="pub fn read(path: &str) -> std::io::Result<Vec<u8>> { std::fs::read(path) }",
        after="pub fn size(data: &[u8]) -> usize { data.len() }",
    ),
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
        "serde-bool-codec",
        "exceptions",
        FrozenOrderedDict.of({FIXTURE: CODEC}),
        NO_OUTPUT,
        *(
            Found(
                rule="serde-bool-codec", path=PurePosixPath(FIXTURE), line=line
            )
            for line in (4, 8, 12, 16, 20, 24)
        ),
    ),
    case(
        "serde-bool-codec",
        "exceptions",
        FrozenOrderedDict.of({FIXTURE: OTHER}),
        NO_OUTPUT,
    ),
    case(
        "serde-wire-enum",
        "exceptions",
        FrozenOrderedDict.of({FIXTURE: CANNON}),
        NO_OUTPUT,
        Found(rule="serde-wire-enum", path=PurePosixPath(FIXTURE), line=9),
    ),
    case(
        "serde-wire-enum",
        "exceptions",
        FrozenOrderedDict.of({FIXTURE: WIRE_ENUM}),
        NO_OUTPUT,
    ),
    case(
        PROFILE_OVERRIDE,
        "exceptions",
        FrozenOrderedDict.of({
            PROPERTY_TEST: LOCAL_PROFILE,
            UNIT_HELPERS: DETACHED_TEST_HELPERS,
        }),
        NO_OUTPUT,
        Found(rule=PROFILE_OVERRIDE, path=PurePosixPath(PROPERTY_TEST), line=5),
        Found(rule=PROFILE_OVERRIDE, path=PurePosixPath(PROPERTY_TEST), line=6),
        Found(rule=PROFILE_OVERRIDE, path=PurePosixPath(UNIT_HELPERS), line=5),
        Found(
            rule=NONDETERMINISTIC_INPUT,
            path=PurePosixPath(UNIT_HELPERS),
            line=10,
        ),
    ),
    case(
        NONDETERMINISTIC_INPUT,
        "exceptions",
        library(NATIVE_ENTROPY)
        | FrozenOrderedDict.of({PROPERTY_TEST: PROPERTY_ENTROPY}),
        NO_OUTPUT,
        Found(rule=NONDETERMINISTIC_INPUT, path=PurePosixPath(LIBRARY), line=4),
        Found(rule=NONDETERMINISTIC_INPUT, path=PurePosixPath(LIBRARY), line=8),
        Found(
            rule=NONDETERMINISTIC_INPUT,
            path=PurePosixPath(PROPERTY_TEST),
            line=2,
        ),
        Found(
            rule=NONDETERMINISTIC_INPUT,
            path=PurePosixPath(PROPERTY_TEST),
            line=5,
        ),
        Found(
            rule=NONDETERMINISTIC_INPUT,
            path=PurePosixPath(PROPERTY_TEST),
            line=6,
        ),
    ),
    case(
        PROFILE_OVERRIDE,
        "exceptions",
        FrozenOrderedDict.of({PROPERTY_TEST: FIXED_TEST_INPUTS}),
        NO_OUTPUT,
    ),
    case(
        NONDETERMINISTIC_INPUT,
        "exceptions",
        FrozenOrderedDict.of({PROPERTY_TEST: FIXED_TEST_INPUTS}),
        NO_OUTPUT,
    ),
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
        library(CHOICE),
        FrozenOrderedDict.of({SCAN: ""}),
    ),
))


COMPILER_CASES: Final = FrozenList(
    case for case in CASES if case.check == RESOLVED
)
POLICY_CASES: Final = FrozenList(
    case for case in CASES if case.check == "exceptions"
)
TOOL_CASES: Final = FrozenList(
    case for case in CASES if case.check not in {RESOLVED, "exceptions"}
)
