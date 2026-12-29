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
    assert FrozenList(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "shared-owner"
    ) == (3, 4, 6, 7, 9)
    check_review(
        tmp_path, rule="model-shared-owner", lines=FrozenList((10, 14, 15, 16))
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
        tmp_path, rule="model-collected-iterator", lines=FrozenList((2, 8))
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
    check_review(tmp_path, rule="model-state-clone", lines=FrozenList((2,)))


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
    assert FrozenList(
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
    assert FrozenList(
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
    assert FrozenList(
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
