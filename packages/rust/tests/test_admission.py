from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import AnalysisMode, analysed
from standards_testkit import shells
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet

from tests.compiler import fixture_driver
from tests.crates import MANIFEST, crate
from tests.test_resolved_fixtures import compiler_verdict, sites


def test_total_lookup_and_priority_search(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""#[derive(Clone, Copy, PartialEq)]
pub enum Key { A, B }
const FULL: [(Key,u8);2] = [(Key::A,1),(Key::B,1)];
const REPEAT: [(Key,u8);2] = [(Key::A,1),(Key::A,2)];
const PART: [(Key,u8);1] = [(Key::A,1)];
pub fn find(k: Key) {
    let _ = FULL.iter().find(|(key,_)| *key == k);
    let _ = FULL.iter().find(|row| k == row.0);
    let _ = PART.iter().find(|row| row.0 == k);
    let _ = REPEAT.iter().find(|row| row.0 == k);
    let _ = FULL.iter().filter(|r| r.1 > 0).find(|r| r.0 == k);
    let _ = FULL.iter().find(|row| row.0 == Key::B);
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        line for rule, line in sites(verdict) if rule == "keyed-table"
    ) == (7, 8)


def test_select_data_before_a_shared_call(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""#[derive(Clone, Copy)]
pub enum Part { Opening, Delivery, Ending }
const BORROWED: &[u8] = &[0];
const TITLE: &[u8] = &[1];
const STORY: &[u8] = &[2];
const END: &[u8] = &[3];
use TITLE as SAME;
pub struct Rows;
impl Rows {
    fn admit(&mut self, input: &[u8], mask: &[u8]) {}
    fn omit(&mut self, input: &[u8], mask: &[u8]) {}
    fn mark<T>(&mut self, value: T) {}
    fn read(&self, key: u8) -> u8 { key }
}
pub fn play(rows: &mut Rows, other: &mut Rows, part: Part, input: &[u8]) {
    match part {
        Part::Opening => rows.admit(BORROWED, TITLE),
        Part::Delivery => rows.admit(BORROWED, STORY),
        Part::Ending => rows.admit(BORROWED, END),
    }
    match part { Part::Opening => rows.admit(input, TITLE), _ => rows.admit(input, STORY) }
    match part { Part::Opening => rows.mark(1), _ => rows.mark(2) }
    match part { Part::Opening => rows.mark(Part::Ending), _ => rows.mark(Part::Delivery) }
    match part { Part::Opening => { rows.mark(-1); }, _ => { rows.mark(2); } }
    match part { Part::Opening => rows.mark(u16::MIN), _ => rows.mark(u16::MAX) }
    let mask = match part { Part::Opening => TITLE, _ => STORY };
    rows.admit(BORROWED, mask);
    match part { Part::Opening => rows.admit(input, TITLE), _ => other.admit(input, STORY) }
    match part { Part::Opening => rows.admit(input, TITLE), _ => rows.omit(input, STORY) }
    match part { Part::Opening => rows.admit(input, TITLE), _ => rows.admit(input, SAME) }
    match part { Part::Opening => rows.admit(TITLE, TITLE), _ => rows.admit(STORY, END) }
    match part { Part::Opening => rows.admit(input, TITLE), _ => rows.admit(input, mask) }
    match part { Part::Opening => rows.mark(1u16), _ => rows.mark(2u32) }
    match part { Part::Opening if input.is_empty() => rows.mark(1), _ => rows.mark(2) }
    match part { Part::Opening => { other.mark(0); rows.mark(1) }, _ => rows.mark(2) }
    let _ = match part { Part::Opening => rows.read(1), _ => rows.read(2) };
    let _ = match part { Part::Opening => Some(1), _ => Some(2) };
    match part { Part::Opening => rows.mark(1), Part::Delivery => rows.mark(2), _ => () }
    match part { Part::Opening => rows.mark(input.len()), _ => rows.mark(2) }
    match part { Part::Opening => rows.mark(1), _ => rows.mark(1) }
    match part { Part::Opening => rows.mark(1), _ => rows.mark(line!()) }
    match part {
        Part::Opening => rows.admit(TITLE, TITLE),
        Part::Delivery => rows.admit(TITLE, STORY),
        Part::Ending => rows.admit(END, TITLE),
    }
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        line for rule, line in sites(verdict) if rule == "select-before-call"
    ) == (16, 21, 22, 23, 24, 25)


def test_selection_preserves_the_lifetime_of_the_match_input(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""use std::sync::mpsc::{Receiver, Sender, TryRecvError};
struct Queue(Receiver<u8>);
impl Queue {
    fn poll(&mut self, delay: u8) -> Option<u8> {
        match self.0.try_recv() {
            Ok(item) => Some(item),
            Err(TryRecvError::Empty) => Some(delay),
            Err(TryRecvError::Disconnected) => None,
        }
    }
}
fn pending(queue: &mut Queue, sender: Sender<u8>, priority: u8) -> Option<u8> {
    match (sender, priority) {
        (_, 0) => queue.poll(5),
        _ => queue.poll(1),
    }
}
fn timed(queue: &mut Queue, priority: u8) -> Option<u8> {
    match priority { 0 => queue.poll(5), _ => queue.poll(1) }
}
fn computed(queue: &mut Queue, priority: u8) -> Option<u8> {
    match priority.saturating_sub(1) { 0 => queue.poll(5), _ => queue.poll(1) }
}
enum Priority { Normal, Urgent }
impl Drop for Priority { fn drop(&mut self) {} }
fn owned(queue: &mut Queue, priority: Priority) -> Option<u8> {
    match priority { Priority::Normal => queue.poll(5), _ => queue.poll(1) }
}
const NORMAL: Priority = Priority::Normal;
const URGENT: Priority = Priority::Urgent;
fn enqueue(out: &mut Vec<Priority>, tag: u8) {
    match tag { 0 => out.push(NORMAL), _ => out.push(URGENT) }
}
fn adjusted(out: &mut Vec<&[u8]>, tag: u8) {
    const FIRST: &[u8; 1] = &[1];
    const SECOND: &[u8; 1] = &[2];
    match tag { 0 => out.push(FIRST), _ => out.push(SECOND) }
}
""",
    )
    assert FrozenList.of(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "select-before-call"
    ) == (19,)


def test_selection_preserves_observable_call_sites(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""pub struct Rows;
impl Rows {
    #[track_caller]
    fn record(&mut self, value: u8) -> u32 { std::panic::Location::caller().line() }
}
fn apply(rows: &mut Rows, tag: u8) -> u32 {
    match tag { 0 => rows.record(1), _ => rows.record(2) }
}
fn plain(rows: &mut Vec<u8>, tag: u8) {
    match tag { 0 => rows.push(1), _ => rows.push(2) }
}
""",
    )
    assert sites(compiler_verdict(tmp_path)) == (("select-before-call", 10),)


def test_shared_sites_require_one_meaning_in_every_module(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(project, source="mod simple;\n")
    src = project / "src"
    include = '#[path = "shared.rs"] mod rows;\n'
    _ = (src / "simple.rs").write_text(
        include
        + "#[derive(Clone, Copy)] pub enum Tag { First, Next }\n"
        + "type Payload = u8;\nimpl Copy for rows::State {}\n"
    )
    _ = (src / "owned.rs").write_text(
        include
        + "pub enum Tag { First, Next(std::sync::mpsc::Sender<u8>) }\n"
        + "type Payload = String;\n"
    )
    _ = (src / "shared.rs").write_text(
        """use super::{Payload, Tag};
#[derive(Clone)]
pub struct State { payload: Payload }
impl State {
    fn replace(&mut self, value: Payload) { self.payload = value; }
}
fn append(rows: &mut Vec<u8>, tag: Tag) {
    match tag { Tag::First => rows.push(1), other => rows.push(2) }
}
"""
    )
    for modules, expected in (
        ("mod simple;", ("select-before-call",)),
        ("mod owned;", ()),
        ("mod simple; mod owned;", ()),
        ("mod owned; mod simple;", ()),
    ):
        _ = (src / "lib.rs").write_text(modules)
        verdict = shells.checked(
            "rust", check="rules", given=real(project, tools=SUBPROCESSES)
        )
        assert (
            FrozenList.of(
                rule
                for rule, _ in sites(verdict)
                if rule in {"select-before-call", "state-clone"}
            )
            == expected
        )


def test_selection_requires_agreement_on_the_argument(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""struct Rows;
impl Rows { fn put(&mut self, left: u8, right: u8) {} }
const FIRST: u8 = 1;
const SECOND: u8 = 2;
#[cfg(test)] use FIRST as LEFT;
#[cfg(not(test))] use SECOND as LEFT;
#[cfg(test)] use SECOND as RIGHT;
#[cfg(not(test))] use FIRST as RIGHT;
fn place(rows: &mut Rows, tag: u8) {
    match tag { 0 => rows.put(FIRST, FIRST), _ => rows.put(LEFT, RIGHT) }
}
fn plain(rows: &mut Rows, tag: u8) {
    match tag { 0 => rows.put(FIRST, FIRST), _ => rows.put(FIRST, SECOND) }
}
""",
    )
    assert sites(compiler_verdict(tmp_path)) == (("select-before-call", 13),)


def test_cast_proof_matches_character_columns(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""pub const fn widen(é: u8) -> u16 { é as u16 }
pub const fn narrow(é: u16) -> u8 { é as u8 }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        line for rule, line in sites(verdict) if rule == "construct-expr-cast"
    ) == (2,)


def test_private_field_has_one_visibility_decision(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""struct State { pub(in crate) number: u8 }
pub struct Port { pub(in crate) number: u8 }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenOrderedSet.of(
        (rule, line)
        for rule, line in sites(verdict)
        if rule in {"pub-field-private-struct", "vis-crate"}
    ) == FrozenOrderedSet(("pub-field-private-struct", 1), ("vis-crate", 2))


def test_discarded_results_keep_the_error_visible(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""type Saved = Result<u8, u8>;
fn save() -> Saved { Err(4) }
fn lost() { _ = save(); }
fn ignored() { let _ = save(); }
fn kept() -> Saved { let _ = save()?; Ok(2) }
fn value() { _ = 3; }
fn count() { let _ = 4; }
fn observed(result: Saved) -> Saved { let _ = result; result }
fn success() { let _ = Saved::Ok(1); }
struct Store;
impl Store { fn save(&self) -> Saved { Err(4) } }
fn method(store: &Store) { let _ = store.save(); }
fn format_message(text: &mut String) {
    use std::fmt::Write as _;
    let _ = writeln!(text, "done");
}
fn write_message(out: &mut impl std::io::Write) {
    let _ = out.write_all(b"done");
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenOrderedSet.of(
        (rule, line)
        for rule, line in sites(verdict)
        if rule in {"discarded-result-error", "construct-expr-infer"}
    ) == FrozenOrderedSet(
        ("discarded-result-error", 3),
        ("discarded-result-error", 4),
        ("discarded-result-error", 12),
        ("discarded-result-error", 18),
        ("construct-expr-infer", 6),
    )


def test_discarded_records_and_counters(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""pub fn read(bytes: &[u8], a: &[u8;4]) {
    let _ = bytes.as_chunks::<2>().0;
    let (_, _) = bytes.as_chunks::<3>();
    let (_, []) = bytes.as_chunks::<3>() else { return };
    let _ = a.as_chunks::<2>().0;
    let _ = bytes.as_chunks::<1>().0;
    let _ = (0_u16..).zip(bytes);
    let _ = bytes.iter().zip(0_u8..);
    let _ = (0_u8..).zip(a);
    let _ = bytes.iter().zip(0_usize..);
    let _ = (0..300).filter_map(|v| u8::try_from(v).ok());
    let _ = (0..300).filter_map(|v| u8::try_from(v).ok().map(u16::from));
    let _ = (0..300).filter_map(|v| (v > 0).then_some(v));
    let _ = (0..300).map(u8::try_from).collect::<Result<Vec<_>,_>>();
    let _ = bytes.as_chunks::<2>().0.get(3);
}
pub fn checked() -> Result<Vec<u8>, std::num::TryFromIntError> {
    (0..300).map(u8::try_from).collect()
}
""",
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule != "zip-pairs-by-position"
    ) == (
        ("partial-byte-record", 2),
        ("partial-byte-record", 3),
        ("narrow-zip-counter", 7),
        ("narrow-zip-counter", 8),
        ("filter-map-conversion", 11),
        ("filter-map-conversion", 12),
        ("discarded-result-error", 14),
    )


def test_wire_guarantees(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""use serde::{Serialize,Deserialize};
#[derive(Deserialize)]
#[serde(try_from = "Vec<u16>")]
struct Rows(Vec<u16>);
impl TryFrom<Vec<u16>> for Rows {
    type Error = String;
    fn try_from(v: Vec<u16>) -> Result<Self, String> {
        if v.len() == 2 { Ok(Self(v)) } else { Err(String::new()) }
    }
}
impl Rows {
    pub fn bad(&mut self) -> &mut Vec<u16> { &mut self.0 }
    pub fn good(&mut self) -> &mut [u16] { &mut self.0 }
}
#[derive(Deserialize)]
struct Extra { #[serde(skip)] cached: Vec<u16> }
#[derive(Clone, Copy)]
struct Tick(u8);
impl Tick { fn step(&mut self) { self.0 = 1; } }
#[derive(Clone)]
struct Live(Vec<u8>);
impl Live { fn step(&mut self) { self.0.clear(); } }
#[derive(Serialize,Clone)]
#[serde(into = "Vec<u16>")]
struct Table(Vec<u16>);
impl From<Table> for Vec<u16> { fn from(v: Table) -> Self { v.0 } }
#[derive(Serialize,Clone)]
#[serde(into = "Vec<u16>")]
struct Reversed(Vec<u16>);
impl From<Reversed> for Vec<u16> { fn from(v: Reversed) -> Self { v.0.into_iter().rev().collect() } }
struct Buffer(Vec<u16>);
impl Buffer { pub fn grow(&mut self) -> &mut Vec<u16> { &mut self.0 } }
mod nested {
    use serde::Serialize;
    #[derive(Clone, Serialize)]
    struct Colour(u8);
    #[derive(Clone, Serialize)]
    #[serde(into = "Vec<Colour>")]
    struct Colours(Vec<Colour>);
    impl From<Colours> for Vec<Colour> { fn from(v: Colours) -> Self { v.0 } }
}
""",
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenOrderedSet.of(
        (rule, line)
        for rule, line in sites(verdict)
        if rule
        in {
            "serde-keys",
            "state-clone",
            "checked-vector-escape",
            "cloned-wire-vector",
        }
    ) == FrozenOrderedSet(
        ("checked-vector-escape", 12),
        ("serde-keys", 16),
        ("cloned-wire-vector", 24),
        ("cloned-wire-vector", 38),
    )


def test_operators(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""struct Point(i16);
struct Shift(i16);
use std::ops::{Add,Sub};
impl Add<Shift> for Point {
    type Output = Self;
    fn add(self, rhs: Shift) -> Self { Self(self.0.wrapping_add(rhs.0)) }
}
impl Sub<Point> for Point {
    type Output = Shift;
    fn sub(self, rhs: Point) -> Shift { Shift(self.0.wrapping_sub(rhs.0)) }
}
impl Add<i16> for Point {
    type Output = Self;
    fn add(self, rhs: i16) -> Self { Self(self.0.wrapping_add(rhs)) }
}
impl std::ops::Mul<Shift> for Point {
    type Output = Self;
    fn mul(self, rhs: Shift) -> Self { Self(self.0.wrapping_mul(rhs.0)) }
}
impl std::ops::AddAssign<Shift> for Point {
    fn add_assign(&mut self, rhs: Shift) { self.0 = self.0.wrapping_add(rhs.0); }
}
type Offset = Shift;
fn translate(p: Point, d: Offset) -> Point { p + d }
fn difference(p: Point, q: Point) -> Shift { p - q }
fn method(p: Point, d: Offset) -> Point { p.add(d) }
fn qualified(p: Point, q: Point) -> Shift { Sub::sub(p,q) }
fn wrong(p: Point, d: Shift) -> Point { p * d }
fn assign(mut p: Point, d: Shift) { p += d; }
struct Counter;
impl Counter { fn add(self, _: Shift) {} }
fn unrelated(c: Counter, d: Shift) { c.add(d); }
fn primitive(p: Point, n: i16) -> Point { p.add(n) }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert (
        FrozenList.of(
            line for rule, line in sites(verdict) if rule == "impl-trait"
        )
        == ()
    )
    assert FrozenList.of(
        line for rule, line in sites(verdict) if rule == "domain-arithmetic"
    ) == (26, 27, 28, 29)


def test_canonical(tmp_path: Path) -> None:
    variants = ",".join(f"V{i}" for i in range(257))
    crate(
        tmp_path,
        source="""use serde::Serialize;
use std::collections::{HashMap,BTreeMap};
pub fn try_to_bytes<T: Serialize>(_: &T) {}
pub fn try_identity_bytes<T: Serialize>(_: &T) {}
type Fields = HashMap<String,String>;
#[derive(Serialize)] struct Child { rows: Vec<Fields> }
#[derive(Serialize)] struct Ordered { rows: BTreeMap<String,u8> }
#[derive(Serialize)] struct Optional { #[serde(skip_serializing_if = "Option::is_none")] field: Option<u8> }
#[derive(Serialize)] struct Skipped { #[serde(skip)] rows: Fields }
#[derive(Serialize)] enum Large { VARIANTS }
fn check(a: Child,b: Ordered,c: Optional,d: Skipped,e: Large) {
    try_to_bytes(&a);
    try_identity_bytes(&a);
    try_to_bytes(&b);
    try_to_bytes(&c);
    try_to_bytes(&d);
    try_to_bytes(&e);
    try_identity_bytes(&e);
}
""".replace("VARIANTS", variants),
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST.replace("example", "canonical")
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    reports = ok(
        analysed(given, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver())
        > runtime.run(core_limit=1)
    )
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet.of(
        (row.rule, row.site.line)
        for report in reports
        for row in report.findings
        if row.rule
        in {"canonical-unordered", "positional-omission", "checkpoint-tag"}
    ) == FrozenOrderedSet(
        ("canonical-unordered", 12),
        ("canonical-unordered", 13),
        ("positional-omission", 15),
        ("checkpoint-tag", 17),
    )


def test_fixture_decoders_and_review_evidence(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""use serde::Deserialize;
#[derive(Deserialize)] struct Row {
    #[serde(default)] input: Option<u8>,
    #[serde(default)] actions: Vec<u8>,
    #[serde(default = "empty")] other: Option<u8>,
}
fn empty() -> Option<u8> { Some(1) }
fn read(text: &str) -> Result<Row, toml::de::Error> { toml::from_str(text) }
#[derive(Deserialize)] struct Positional { #[serde(default)] opt: Option<u8> }
#[derive(Deserialize)] enum Key { A, B }
#[derive(Deserialize)] enum Wire { A, B }
#[derive(Deserialize)] enum Named { #[serde(rename = "a")] A, B }
fn admit(x: Wire) -> Key { match x { Wire::A => Key::A, Wire::B => Key::B } }
fn save(x: Key) -> Wire { match x { Key::A => Wire::A, Key::B => Wire::B } }
fn named(x: Named) -> Key { match x { Named::A => Key::A, Named::B => Key::B } }
fn produce(x: Key) -> Named { match x { Key::A => Named::A, Key::B => Named::B } }
struct Test { readings: Vec<u8>, a: Option<u8>, b: Option<u8> }
fn cases(t: &Test) {
    for v in t.readings.iter() { assert_eq!(*v,1); }
    if t.a.is_some() && t.b.is_some() { return }
    let _ = [t.a,t.b].into_iter().flatten();
}
""",
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\ntoml = "1"\n'
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    reports = ok(
        analysed(given, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver())
        > runtime.run(core_limit=1)
    )
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet.of(
        (row.rule, row.site.line)
        for report in reports
        for row in report.findings
        if row.rule
        in {
            "redundant-option-default",
            "duplicate-fixture-enum",
            "model-test-sequence",
            "model-optional-guard",
            "model-optional-order",
        }
    ) == FrozenOrderedSet(
        ("redundant-option-default", 3),
        ("duplicate-fixture-enum", 13),
        ("model-optional-guard", 20),
        ("model-optional-order", 21),
    )


def test_index_rebuild_and_mutable_vector(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""use serde::Deserialize;
use std::collections::BTreeMap;
#[derive(Deserialize)] struct Rows { values: Vec<u16> }
#[derive(Deserialize)]
#[serde(try_from = "Rows")]
struct Table {
    values: Vec<u16>,
    #[serde(skip)] index: BTreeMap<u16,usize>,
    #[serde(skip)] stale: BTreeMap<u16,usize>,
}
impl TryFrom<Rows> for Table {
    type Error=String;
    fn try_from(row:Rows)->Result<Self,String> { Self::new(row.values) }
}
fn lookup(rows:&[u16])->Result<BTreeMap<u16,usize>,String>{
    let mut index=BTreeMap::new();
    for (i,&key) in rows.iter().enumerate() {
        if index.insert(key,i).is_some() { return Err(String::new()) }
    }
    Ok(index)
}
impl Table {
    fn new(values:Vec<u16>)->Result<Self,String>{
        let index=lookup(&values)?;
        Ok(Self{values,index,stale:BTreeMap::new()})
    }
}
pub struct Checked(pub Vec<u16>);
impl Checked {
    fn new(words:Vec<u16>)->Option<Self>{
        if words.len()==2 {Some(Self(words))} else {None}
    }
}
impl std::ops::Deref for Checked {
    type Target=Vec<u16>;
    fn deref(&self)->&Self::Target {&self.0}
}
impl std::ops::DerefMut for Checked {
    fn deref_mut(&mut self)->&mut Self::Target {&mut self.0}
}
""",
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    reports = ok(
        analysed(given, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver())
        > runtime.run(core_limit=1)
    )
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet.of(
        (row.rule, row.site.line)
        for report in reports
        for row in report.findings
        if row.rule in {"checked-serde", "checked-vector-escape"}
    ) == FrozenOrderedSet(
        ("checked-serde", 5),
        ("checked-serde", 8),
        ("checked-vector-escape", 28),
        ("checked-vector-escape", 38),
    )
