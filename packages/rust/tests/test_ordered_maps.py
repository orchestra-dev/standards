from hashlib import sha256
from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.ast_grep import Match, Position
from checks.base.items import UNNAMED
from checks.base.values import reason_of
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import ok
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, to

from standards_rust.languages.resolved import analysed
from standards_rust.rules.resolved import Diagnostic, Report, syntax_evidence
from tests.crates import MANIFEST

KEY: Final = """\
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Cue { Arrive, Depart, Extra }
#[derive(Clone, Copy)]
pub struct Clip { pub ticks: u16 }
pub const A: Clip = Clip { ticks: 19 };
pub const B: Clip = Clip { ticks: 41 };
"""
MAP: Final = "use std::collections::BTreeMap as Map;\n"


def map_findings(
    root: Path,
    files: OrderedMapping[str, str],
) -> OrderedSequence[str]:
    project = tracked_project(root / "project", files=files)
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert reason_of(result.status) is None
    locations = sorted(
        (row.path, row.line, row.rule)
        for row in result.findings
        if row.rule in {"tuple-ours", "ord-host"}
    )
    return FrozenList.of(
        f"{path}:{line}: {rule}" for path, line, rule in locations
    )


def test_only_standard_map_collections_consume_implicit_pairs(
    tmp_path: Path,
) -> None:
    source = (
        MAP
        + """\
fn ordered(items: Vec<u8>) -> Map<u8, u8> {
    items.into_iter().map(|i| (i, i)).collect()
}
fn stored(items: Vec<u8>) {
    let pairs = items.into_iter().map(|i| (i, i)).collect();
    carry(pairs)
}
fn carry<T>(_: Vec<T>) {}
struct Store;
impl Store {
    fn collect(self) -> Map<u8, u8> { Map::new() }
}
fn custom(items: Vec<u8>) -> Map<u8, u8> {
    items.into_iter().map(|i| (i, i)).collect::<Vec<_>>();
    Store.map(|i| (i, i)).collect()
}
impl Store {
    fn map<T>(self, _: impl Fn(u8) -> T) -> Self { self }
}
fn nested(items: Vec<u8>) {
    let _ = items.into_iter().map(|i| (i, (i, i))).collect::<Map<_, _>>();
}
fn lookup(items: Vec<u8>) -> std::collections::HashMap<u8, u8> {
    items.into_iter().map(|i| (i, i)).collect()
}
fn constructed() -> Map<u8, u8> {
    vec![1, 2].into_iter().map(|i| (i, i)).collect()
}
fn split(items: Vec<u8>) -> (Vec<u8>, Vec<u8>) {
    items.into_iter().map(|i| (i, i)).unzip()
}
fn optional(items: Vec<u8>) -> Map<u8, u8> {
    items.into_iter().filter_map(|i| Some((i, i))).collect()
}
fn checked(items: Vec<u8>) -> Result<Map<u8, u8>, ()> {
    items.into_iter().map(|i| { Ok((i, i)) }).collect()
}
fn from_array(i: u8) -> Map<u8, u8> {
    [(i, i)].into()
}
fn duplicate() -> Map<u8, u8> {
    [(1, 2), (1, 3)].into()
}
fn list(items: Vec<u8>) -> Result<Vec<(u8, u8)>, ()> {
    items.into_iter().map(|i| Ok((i, i))).collect()
}
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    ) == (
        "src/lib.rs:6: tuple-ours",
        "src/lib.rs:15: tuple-ours",
        "src/lib.rs:16: tuple-ours",
        "src/lib.rs:22: tuple-ours",
        "src/lib.rs:30: tuple-ours",
        "src/lib.rs:43: tuple-ours",
        "src/lib.rs:43: tuple-ours",
        "src/lib.rs:45: tuple-ours",
        "src/lib.rs:46: tuple-ours",
    )


def test_key_order_includes_test_targets_and_requires_a_real_key(
    tmp_path: Path,
) -> None:
    source = (
        KEY
        + MAP
        + """\
struct Bank { clips: std::sync::Arc<Map<Cue, Clip>> }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Value { One, Two }
struct Table { rows: Map<Cue, Value> }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Selected { One, Two }
#[cfg(test)] fn selected() -> std::collections::BTreeSet<Selected> { Default::default() }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Stage { Before, After }
fn stages() -> std::collections::BTreeSet<Stage> { Default::default() }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Payload { Frame(u8) }
fn payload() -> Map<Payload, Clip> { Default::default() }
mod lookalike {
    struct BTreeMap<K, V>(K, V);
    #[derive(PartialEq, Eq, PartialOrd, Ord)]
    struct Rank { index: u8 }
    struct Holder { table: BTreeMap<Rank, u8> }
}
#[derive(PartialEq, Eq, PartialOrd, Ord)]
struct Real { index: u8 }
struct Board { table: Map<Real, u8> }
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    ) == (
        "src/lib.rs:9: ord-host",
        "src/lib.rs:23: ord-host",
    )


def test_ordered_uses_cross_crates_and_keep_enum_priority_visible(
    tmp_path: Path,
) -> None:
    source = (
        KEY
        + """\
#[derive(PartialEq, Eq, PartialOrd, Ord)]
pub struct Address { pub bank: u8 }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
pub struct Frame { pub tick: usize }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
pub enum Group { One, Two }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
pub struct Index { pub group: Group }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
pub enum Priority { First, Second }
pub fn entries() -> std::collections::BTreeSet<Priority> { Default::default() }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
pub enum Ranked { One, Two }
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
            "tests/consumer.rs": """\
use example::{Address, Cue, Frame, Index, Priority};
use std::collections::{BinaryHeap, BTreeSet};
fn visit(queue: BinaryHeap<Address>, frames: &mut [Frame], keys: BTreeSet<Index>) {
    frames.sort_unstable();
    let _ = BTreeSet::from([Cue::Arrive]);
    let _ = Priority::First < Priority::Second;
    let _ = BTreeSet::from([example::Ranked::One]);
    let _ = example::Ranked::One.cmp(&example::Ranked::Two);
}
""",
        }),
    ) == ("src/lib.rs:15: ord-host", "src/lib.rs:18: ord-host")


def test_fixture_results_require_named_bindings_in_test_files(
    tmp_path: Path,
) -> None:
    helpers = """struct Fixture;
impl Fixture {
    fn start(&self, run: u8, mut rows: u8) -> Result<(u8, u8, u8), ()> {
        let seed = rows;
        rows += 1;
        Ok((run, rows, seed))
    }
}
fn pair(a: u8, b: u8) -> Result<(u8, u8), ()> { Ok((a, b)) }
"""
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": helpers,
            "tests/fixture.rs": helpers
            + """fn values(a: u8) -> Result<(u8, u8), ()> { Ok((a, 1)) }
fn plain(a: u8, b: u8) -> (u8, u8) { (a, b) }
""",
        }),
    ) == (
        "src/lib.rs:3: tuple-ours",
        "src/lib.rs:6: tuple-ours",
        "src/lib.rs:9: tuple-ours",
        "src/lib.rs:9: tuple-ours",
        "tests/fixture.rs:10: tuple-ours",
        "tests/fixture.rs:10: tuple-ours",
        "tests/fixture.rs:11: tuple-ours",
        "tests/fixture.rs:11: tuple-ours",
    )


def test_map_literals_prove_each_key_and_value_across_crates(
    tmp_path: Path,
) -> None:
    consumer = (
        MAP
        + """\
use example::{Cue, Clip, A, B};
type Alias = Cue;
fn build() -> Clip { A }
fn rows(cue: Cue) {
    let café = Map::from([(Cue::Arrive, A), (Alias::Depart, build())]);
    let _ = Map::from([(Cue::Arrive, A), (Alias::Arrive, B)]);
    let _ = Map::from([(Cue::Arrive, A), (cue, B)]);
    let _ = Map::from([(Cue::Arrive, (A, B))]);
    let _ = Map::from([(Cue::Depart, 1u16)]);
    let stored = [(Cue::Arrive, A)];
    let _ = Map::from(stored);
    let _ = Adapter::from([(Cue::Depart, B)]);
    let _ = Map::from([(Cue::Depart, B), (Cue::Arrive, pass!(A))]);
    let _ = Map::from([(Cue::Arrive, B)]); let _ = (Cue::Depart, B);
}
struct Adapter;
impl Adapter { fn from<T>(_: T) -> Map<Cue, Clip> { Map::new() } }
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": KEY,
            "tests/catalogue.rs": "macro_rules! pass { ($e:expr) => { $e }; }\n"
            + consumer,
        }),
    ) == FrozenList.of(
        f"tests/catalogue.rs:{line}: tuple-ours"
        for line in (8, 8, 9, 9, 10, 10, 12, 14, 15, 15, 16)
    )


def test_derived_ord_cannot_prove_handwritten_equality(tmp_path: Path) -> None:
    source = (
        KEY.replace("PartialEq, ", "")
        + MAP
        + """\
#[automatically_derived]
impl PartialEq for Cue { fn eq(&self, _: &Self) -> bool { true } }
fn catalogue() -> Map<Cue, Clip> {
    Map::from([(Cue::Arrive, A), (Cue::Depart, B)])
}
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    ) == (
        "src/lib.rs:1: ord-host",
        "src/lib.rs:11: tuple-ours",
        "src/lib.rs:11: tuple-ours",
    )


@pytest.mark.parametrize(
    "order", FrozenList("mod left; mod right;", "mod right; mod left;")
)
def test_shared_collections_require_unique_compiler_sites(
    tmp_path: Path,
    order: str,
) -> None:
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": order,
            "src/left.rs": '#[path = "shared.rs"] mod shared; type Rows = std::collections::BTreeMap<u8, u8>;',
            "src/right.rs": '#[path = "shared.rs"] mod shared; type Rows = Vec<(u8, u8)>;',
            "src/shared.rs": KEY
            + MAP
            + """\
fn catalogue() -> Map<Cue, Clip> { Map::from([(Cue::Arrive, A)]) }
fn rows() -> super::Rows { (0..2).map(|i| (i, i)).collect() }
""",
        }),
    ) == (
        "src/right.rs:1: tuple-ours",
        "src/shared.rs:1: ord-host",
        "src/shared.rs:8: tuple-ours",
        "src/shared.rs:9: tuple-ours",
    )


def test_key_order_stays_explicit_for_priority_and_numeric_identity(
    tmp_path: Path,
) -> None:
    source = (
        KEY
        + MAP
        + """\
fn ranked(table: Map<Cue, Clip>, first: Cue, second: Cue) -> bool {
    first < second && table.contains_key(&first)
}
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Stage { First, Second }
fn position(table: Map<Stage, Clip>, key: Stage) -> usize { key as usize }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Choice { First, Second }
fn choose(set: Map<Choice, u8>, a: Choice, b: Choice) -> Choice { a.max(b) }
#[derive(PartialEq, Eq)]
#[derive(Ord)]
#[derive(PartialOrd)]
enum Stable { One, Two }
fn bank() -> Map<Stable, Clip> { Map::new() }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Winner { One, Two }
fn select(set: std::collections::BTreeSet<Winner>) -> Option<Winner> { set.into_iter().min() }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Step { One, Two }
fn sort(table: Map<Step, Clip>, steps: &mut [Step]) { steps.sort(); }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Priority { One, Two }
fn highest(table: Map<Priority, Clip>) -> Option<Clip> { table.last_key_value().map(|entry| *entry.1) }
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    ) == (
        "src/lib.rs:1: ord-host",
        "src/lib.rs:11: ord-host",
        "src/lib.rs:14: ord-host",
        "src/lib.rs:22: ord-host",
        "src/lib.rs:25: ord-host",
        "src/lib.rs:28: ord-host",
    )


def test_different_declarations_and_partial_arrays_keep_the_whole_literal(
    tmp_path: Path,
) -> None:
    source = (
        KEY
        + MAP
        + """\
#[cfg(test)] struct Value { count: u8 }
#[cfg(not(test))] struct Value { count: u16 }
fn catalogue() {
    let _ = Map::from([(Cue::Arrive, Value { count: 1 }), (Cue::Depart, Value { count: 2 })]);
    let _ = Map::from([(Cue::Arrive, A), #[cfg(test)] (Cue::Depart, B)]);
    let entry = (Cue::Arrive, A);
    let _ = Map::from([entry, (Cue::Depart, B)]);
    let make = Map::from;
    let _: Map<Cue, Clip> = make([(Cue::Arrive, A)]);
    let _ = Map::from([(Cue::Arrive, A), #[cfg(any())] (Cue::Depart, B)]);
    let _ = Map::from([(Cue::Arrive, Bundle { pairs: Vec::new() })]);
    let _ = Map::from([(Cue::Arrive, Wrapped(A))]);
}
struct Wrapped(Clip);
struct Bundle {
    pairs: Vec<(u8, u8)>,
}
"""
    )
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    ) == FrozenList.of(
        f"src/lib.rs:{line}: tuple-ours"
        for line in (11, 11, 12, 12, 13, 14, 16, 17, 17, 18, 23)
    )


def written_pair(row: Diagnostic) -> Match:
    site = row.site
    return Match(
        path=PurePosixPath("src/lib.rs"),
        line=site.line,
        column=site.column - 1,
        end=Position(line=site.end_line, column=site.end_column - 1),
        item=UNNAMED,
        rule="tuple-ours",
        message="entry",
    )


def test_incomplete_evidence_never_releases_part_of_a_literal(
    tmp_path: Path,
) -> None:
    source = (
        KEY
        + MAP
        + """\
fn catalogue() -> Map<Cue, Clip> {
    Map::from([(Cue::Arrive, A), (Cue::Depart, B)])
}
"""
    )
    project = tracked_project(
        tmp_path / "project",
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    )
    reports = ok(
        analysed(real(project, tools=SUBPROCESSES)) > runtime.run(core_limit=1)
    )
    assert isinstance(reports, FrozenList)
    first, second = reports
    first_row, second_row = FrozenList.of(
        row for row in first.findings if row.rule == "map-pair"
    )
    one = written_pair(first_row)
    two = written_pair(second_row)
    digest = sha256(source.encode()).hexdigest()

    def accepted(other: Report, *matches: Match, stamp: str = digest) -> int:
        evidence = syntax_evidence(
            FrozenList.of(matches),
            reports=FrozenList(first, other),
            project=PurePosixPath(project),
            hashes=FrozenOrderedDict((first_row.site.path, stamp)),
        )
        return sum(row.rule == "map-pair" for row in evidence)

    assert accepted(second, one, two) == 2
    assert accepted(second, one, two, stamp="0" * 64) == 0
    assert accepted(second, one, amend(two, to(Match, end=None))) == 0
    assert accepted(second, one, two, two) == 0
    missing = amend(second, to(Report, findings=FrozenList(first_row)))
    repeated = amend(
        second,
        to(Report, findings=FrozenList(first_row, second_row, second_row)),
    )
    assert accepted(missing, one, two) == 0
    assert accepted(repeated, one, two) == 0


def test_order_follows_the_key_parameter_through_wrappers(
    tmp_path: Path,
) -> None:
    assert map_findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": """use std::collections::BTreeMap;
struct Table<K, V> { rows: BTreeMap<K, V> }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
struct Place<const LIMIT: usize> { at: usize }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Value { One, Two }
struct Rows { data: Table<Place<5>, Value> }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Group { One, Two }
#[derive(PartialEq, Eq, PartialOrd, Ord)]
struct Slot { key: Option<Group> }
struct Board { slots: Table<Slot, u8> }
""",
        }),
    ) == ("src/lib.rs:5: ord-host",)
