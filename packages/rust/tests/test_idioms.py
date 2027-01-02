from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import repository
from std.collections import FrozenList

from tests.crates import MANIFEST, crate
from tests.test_resolved_fixtures import compiler_verdict, sites
from tests.test_traversal import check_review


def test_ownership_uses_resolved_types_and_thread_handoffs(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""use std::rc::Rc as Local;
use std::sync::Arc;
type Pointer = std::rc::Weak<u32>;
struct State { inner: Option<Local<u32>> }
struct Rc(u32);
fn use_pointer(p: Local<u32>) {
    let _ = Local::clone(&p);
    let _ = Rc(5);
    let _ = Local::new(3);
    let _ = Arc::new(1);
    let shared = Arc::new(3);
    let worker = Arc::clone(&shared);
    std::thread::spawn(move || *worker);
    let uncertain = Arc::new(0);
    let _ = Arc::clone(&uncertain);
    let _ = Arc::downgrade(&uncertain);
}
""",
    )
    assert FrozenList.of(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "shared-owner"
    ) == (3, 4, 6, 7, 9)
    check_review(
        tmp_path, rule="model-shared-owner", lines=FrozenList(10, 14, 15, 16)
    )


def test_only_iteration_at_all_known_calls_prompts_review(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""fn record(v: u32) -> u32 { println!("{v}"); v }
fn rows() -> Vec<u32> { (0..5).map(record).collect() }
fn indexed() -> Vec<u32> { (0..5).collect() }
fn escapes() -> Vec<u32> { (0..5).collect() }
fn unused() -> Vec<u32> { (0..5).collect() }
pub fn outside() -> Vec<u32> { (0..5).collect() }
struct Table;
impl Table { fn values(&self) -> Vec<u32> { (0..5).collect() } }
fn read() {
    for v in rows() { if v == 1 { break; } }
    let _ = rows().iter().count();
    let _ = indexed().into_iter().last();
    let _ = indexed()[0];
    let _ = escapes().into_iter().last();
    let f = escapes;
    let _ = f().len();
    let _ = outside().iter().count();
    let _ = Table.values().into_iter().next();
}
""",
    )
    check_review(
        tmp_path, rule="model-collected-iterator", lines=FrozenList(2, 8)
    )


def test_independent_state_copies_are_reviewed(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""#[derive(Clone)]
struct State(String);
impl State { fn reset(&mut self) { self.0.clear(); } }
#[derive(Clone, Copy)]
struct Count(u8);
impl Count { fn reset(&mut self) { self.0 = 0; } }
#[derive(Clone)]
struct Snapshot(String);
""",
    )
    check_review(tmp_path, rule="model-state-clone", lines=FrozenList(2))


def test_workspace_item_macros_and_trait_contracts(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""use maker::{quantity, hidden};
quantity!(Beat);
fn calculate(x: u8) -> u8 { hidden!(x) }
impl maker::Read for Beat { type Value = u8; }
fn read<T: maker::Read>() {}
fn name() -> &'static str { maker::label!(Beat) }
""",
    )
    provider = project / "maker"
    crate(
        provider,
        source="""#[macro_export]
macro_rules! quantity {
    ($name:ident) => {
        pub struct $name(u8);
        impl From<u8> for $name { fn from(value: u8) -> Self { Self(value) } }
    };
}
#[macro_export]
macro_rules! hidden { ($x:expr) => { $x + 1 }; }
pub trait Read { type Value; }
#[macro_export]
macro_rules! label { ($field:ident) => { concat!("field.", stringify!($field)) }; }
""",
    )
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "maker")
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST
        + '\n[workspace]\nmembers = ["maker"]\n[dependencies]\nmaker = { path = "maker" }\n'
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(result)
        if rule
        in {
            "construct-macro",
            "construct-item-macro-rules",
            "impl-trait",
            "construct-item-impl-type",
            "type-param",
        }
    ) == (
        ("construct-item-macro-rules", 9),
        ("construct-macro", 3),
        ("impl-trait", 4),
        ("construct-item-impl-type", 4),
        ("type-param", 5),
    )


def test_named_products_external_positions_and_bound_traits(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""struct PadAndCover { pad: u8, cover: u8 }
struct PadAndWater { pad: u8, cover: u8 }
struct Row(u8);
fn read(row: Row, value: std::num::Wrapping<u8>, data: &[u8]) {
    let _ = row.0;
    let _ = value.0;
    let parts = data.split_at(0);
    let _ = parts.0;
    let iter = data.iter();
    let _ = iter.eq(data.iter());
}
trait Model { fn read(&self) -> u8; }
struct Table<T: Model>(T);
#[cfg(test)] mod tests;
""",
    )
    _ = (project / "src/tests.rs").write_text(
        "use super::*;\nuse std::io::*;\n"
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(result)
        if rule
        in {
            "field-position",
            "name-words",
            "construct-item-trait",
            "construct-item-use-glob",
            "lift-eq",
        }
    ) == (
        ("name-words", 2),
        ("field-position", 5),
        ("construct-item-use-glob", 2),
    )


def test_borrowed_and_owned_pairs_and_named_predicates(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""struct Actor;
struct Room { actors: std::collections::BTreeMap<u8, Actor> }
struct Occupied<'a> { slot: u8, actor: &'a Actor }
impl Room {
    fn occupied(&self) -> impl Iterator<Item = (u8, &Actor)> {
        self.actors.iter().map(|(&slot, actor)| (slot, actor))
    }
    fn named(&self) -> impl Iterator<Item = Occupied<'_>> {
        self.actors.iter().map(|(&slot, actor)| Occupied { slot, actor })
    }
    fn owned(self) -> impl Iterator<Item = (u8, Actor)> {
        self.actors.into_iter().map(|(slot, actor)| (slot, actor))
    }
}
fn is_ready(row: &Actor) -> bool { true }
fn send(ready: bool) {}
fn draw(room: &Room) {
    for (slot, actor) in room.occupied() {
        send(is_ready(actor));
        send(slot > 0);
    }
}
""",
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(result)
        if rule
        in {
            "tuple-ours",
            "bool-bound",
            "bool-position",
            "lifetime",
            "lifetime-param",
        }
    ) == (
        ("tuple-ours", 11),
        ("tuple-ours", 12),
        ("bool-position", 16),
        ("bool-bound", 20),
    )


def test_workspace_traits_count_distinct_implementations_including_tests(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""use clean::World as Environment;
struct Game;
impl Environment for Game { type Error = u8; }
fn enter<W: Environment<Error = u8>>(world: W) {}
fn play(world: &impl Environment<Error = u8>) {}
trait World { type Item; }
impl World for Game { type Item = u16; }
fn local<W: World<Item = u16>>(world: W) {}
fn both<W: Environment + World>(world: W) {}
fn one(world: &impl World) {}
impl clean::Answers for Game { fn value(&self) -> u8 { 1 } }
trait Parts { fn part(self) -> u32; }
impl Parts for std::num::Wrapping<u32> { fn part(self) -> u32 { self.0 } }
""",
    )
    clean = project / "clean"
    crate(
        clean,
        source="""pub trait World { type Error; }
pub trait Answers { fn value(&self) -> u8; }
pub struct Turn<W: World>(W);
#[cfg(test)] mod tests {
    struct Fake;
    impl super::World for Fake { type Error = (); }
    impl super::Answers for Fake { fn value(&self) -> u8 { 0 } }
}
""",
    )
    _ = (clean / "Cargo.toml").write_text(MANIFEST.replace("example", "clean"))
    _ = (project / "Cargo.toml").write_text(
        MANIFEST
        + '\n[workspace]\nmembers = ["clean"]\n[dependencies]\nclean = { path = "clean" }\n'
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(result)
        if rule
        in {
            "construct-item-trait",
            "construct-item-impl-type",
            "impl-trait",
            "type-param",
            "impl-trait-arg",
            "construct-generics-assoc-binding",
        }
    ) == (
        ("construct-generics-assoc-binding", 8),
        ("impl-trait-arg", 10),
        ("impl-trait", 7),
        ("construct-item-impl-type", 7),
        ("type-param", 8),
        ("type-param", 9),
    )


def test_checked_writes_and_counters_keep_unrelated_pairs_visible(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""fn fill(rows: &mut [u8], values: &[u8], other: &mut u8) -> Option<()> {
    if let Some(slot) = rows.get_mut(0) { *slot = 1; }
    let amount = 1;
    let count = rows.last_mut()?;
    *count += amount;
    for (slot, &value) in rows.iter_mut().zip(values) { *slot = value; }
    let _ = values.iter().zip(0..u16::MAX);
    let _ = (0..rows.len()).zip(values);
    let _ = values.iter().zip(rows.iter());
    for (slot, &value) in rows.iter_mut().zip(values) { *other = value; }
    for (slot, &value) in rows.iter_mut().zip(values) { *slot = value; log(value); }
    let _ = rows.iter_mut().zip(values);
    Some(())
}
fn log(value: u8) {}
""",
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(result)
        if rule in {"assign-field", "zip-pairs-by-position"}
    ) == (
        ("assign-field", 10),
        ("zip-pairs-by-position", 9),
        ("zip-pairs-by-position", 10),
        ("zip-pairs-by-position", 11),
        ("zip-pairs-by-position", 12),
    )


def test_api_literals_and_direct_fallbacks(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""struct Data { count: u8, rows: Vec<u8> }
const EMPTY: Data = Data { count: 0, rows: Vec::new() };
fn local(flag: bool) {}
impl Data {
    fn apply(&self, count: Option<u8>, rows: Option<&[u8]>) {
        let _ = count.unwrap_or(EMPTY.count);
        let _ = rows.unwrap_or(&self.rows);
        let _ = count.unwrap_or(self.next());
        let _ = std::fs::OpenOptions::new().read(true);
        local(false);
        let _ = Some(true);
    }
    fn next(&self) -> u8 { 0 }
}
impl Iterator for Data {
    type Item = u8;
    fn next(&mut self) -> Option<u8> { None }
    fn size_hint(&self) -> (usize, Option<usize>) { (0, None) }
}
""",
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (rule, line)
        for rule, line in sites(result)
        if rule in {"bool-literal", "choose-default", "tuple-ours"}
    ) == (
        ("choose-default", 8),
        ("bool-literal", 10),
        ("bool-literal", 11),
    )


def test_library_contracts_and_blanket_bounds_preserve_local_choices(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""use std::{fmt::Debug, io::Write as Sink};
trait Row: Clone + Debug {}
impl<T: Clone + Debug> Row for T {}
fn view<T: Row>(row: T) {}
fn borrowed(row: &impl Row) {}
fn log(sink: &mut impl Sink, value: &impl Debug, names: &[impl AsRef<str>]) {}
trait Write { fn send(&self); }
struct Device;
impl Write for Device { fn send(&self) {} }
fn local(sink: &impl Write) {}
struct Label;
impl From<bool> for Label {
    fn from(flag: bool) -> Self { Self }
}
impl From<&'static str> for Label {
    fn from(text: &'static str) -> Self { Self }
}
impl Label { fn new(flag: bool, text: &'static str) -> Self { Self } }
trait Read { fn get(&self) -> u8; }
impl<T: Copy> Read for T { fn get(&self) -> u8 { 1 } }
fn read<T: Read>(value: T) {}
""",
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        sorted(
            (line, rule)
            for rule, line in sites(result)
            if rule
            in {
                "type-param",
                "impl-trait",
                "impl-trait-arg",
                "static-str",
                "bool-position",
            }
        )
    ) == (
        (9, "impl-trait"),
        (10, "impl-trait-arg"),
        (12, "bool-position"),
        (15, "static-str"),
        (18, "bool-position"),
        (18, "static-str"),
        (20, "impl-trait"),
        (21, "type-param"),
    )


def test_zip_requires_the_same_lengths_on_the_path_to_the_pair(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""fn pair(a: &[u8], b: &[u8], c: &[u8], n: usize) -> Option<()> {
    if a.len() == b.len() {
        let _ = a.iter().zip(b);
    } else {
        let _ = a.iter().zip(b);
    }
    if a.len() == c.len() { let _ = a.iter().zip(b); }
    let x = a.get(..n)?;
    let y = b.get(..n)?;
    let _ = x.iter().zip(y);
    let _ = x.iter().zip(c);
    let bytes = a.get(..n.checked_mul(2)?)?;
    let (words, _) = bytes.as_chunks::<2>();
    let _ = words.iter().zip(y);
    let (other, _) = bytes.as_chunks::<4>();
    let _ = other.iter().zip(y);
    assert_eq!(a.len(), b.len());
    assert_eq!(a.len(), c.len());
    let _ = a.iter().zip(b).zip(c);
    Some(())
}
fn changed(mut a: Vec<u8>, b: &[u8]) {
    assert_eq!(a.len(), b.len());
    a.pop();
    let _ = a.iter().zip(b);
}
""",
    )
    assert FrozenList.of(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "zip-pairs-by-position"
    ) == (5, 7, 11, 16, 25)


def test_extend_pairs_domain_conversions_and_callback_stubs(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""use std::collections::BTreeMap;
struct Raw(u8);
pub struct Row(u8);
impl TryFrom<Raw> for Row {
    type Error = ();
    fn try_from(value: Raw) -> Result<Row, ()> { Ok(Row(value.0)) }
}
fn choose(input: Vec<Raw>, map: &mut BTreeMap<u8, Option<u8>>) {
    let rows = input.into_iter().filter_map(|raw| Row::try_from(raw).ok());
    map.extend(rows.map(|row| (row.0, None)));
    let mut pairs = Vec::new();
    pairs.extend((0..8).map(|n| (n, n)));
}
pub struct Items<T = Row> { rows: Vec<T> }
struct Private<T = Row>(T);
pub struct Scalar<T = u8>(T);
fn ordinary(_: Raw) -> Row { panic!("unexpected") }
fn add(map: &mut BTreeMap<u64, Option<u8>>, pairs: &mut Vec<(u64, u8)>) {
    map.extend([1, 2, 3].map(|cut| (cut, None)));
    pairs.extend([1, 2, 3].map(|cut| (cut, 1)));
}
""",
    )
    tests = project / "tests"
    tests.mkdir()
    _ = (tests / "callbacks.rs").write_text(
        """fn rejected(_: &[u8]) -> Option<u8> { panic!("unexpected callback") }
fn action(value: u8) -> u8 { panic!("unexpected {value}") }
fn take(_: impl FnOnce() -> u16) {}
fn never_called() -> u16 { panic!("unexpected") }
#[test] fn provided() {
    take(never_called);
    take(|| panic!("unexpected"));
}
#[test] fn fails() { panic!("unexpected") }
fn stop() { panic!("unexpected") }
"""
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        sorted(
            (str(row.path), row.line, row.rule)
            for row in result.findings
            if row.rule
            in {
                "tuple-ours",
                "type-param",
                "iterator-result-loss",
                "construct-macro",
            }
        )
    ) == (
        ("src/lib.rs", 12, "tuple-ours"),
        ("src/lib.rs", 15, "type-param"),
        ("src/lib.rs", 16, "type-param"),
        ("src/lib.rs", 17, "construct-macro"),
        ("src/lib.rs", 18, "tuple-ours"),
        ("src/lib.rs", 20, "tuple-ours"),
        ("tests/callbacks.rs", 2, "construct-macro"),
        ("tests/callbacks.rs", 9, "construct-macro"),
        ("tests/callbacks.rs", 10, "construct-macro"),
    )


def test_zip_accepts_bounded_reads_and_predicates_using_both_sides(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""fn read(a: &[u8], b: &[u8], c: &[u8], n: usize, start: usize,
        cursor: &mut std::slice::Iter<'_, u8>) -> Option<()> {
    let _ = a.iter().zip(&mut *cursor);
    let values: Vec<u8> = cursor.take(a.len()).copied().collect();
    let _ = a.iter().zip(values);
    let _ = a.iter().zip(b.iter().take(c.len()));
    let padded = b.iter().chain(std::iter::repeat(&0));
    let _ = padded.zip(a);
    let _ = b.iter().chain(std::iter::once(&0)).zip(a);
    let size = n.checked_mul(2)?;
    let bytes = Some(a).and_then(|s| s.get(..size))?;
    let (chunks, _) = bytes.as_chunks::<2>();
    let marks = Some(b).and_then(|s| s.get(..n))?;
    let _ = chunks.iter().zip(marks);
    let span = start..start.checked_add(c.len())?;
    let x = a.get(span.clone())?;
    let y = b.get(span)?;
    let _ = x.iter().zip(y).zip(c);
    let _ = x.iter().zip(a);
    let _ = a.iter().zip(b).all(|(x, y)| x.eq(y));
    let _ = a.iter().zip(b).enumerate().all(|(i, (&x, y))| i == 0 && x == *y);
    let _ = a.iter().zip(b).enumerate().all(|(i, (x, _))| i == usize::from(*x));
    let _ = a.iter().zip(b).all(|(x, _y)| x.eq(&0));
    Some(())
}
""",
    )
    assert FrozenList.of(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "zip-pairs-by-position"
    ) == (6, 9, 19, 22, 23)
