from pathlib import Path

from std.collections import FrozenList

from tests.crates import MANIFEST, crate
from tests.test_traversal import check_review


def test_configuration_follows_the_state_and_caller(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""#[derive(Clone, Copy, Default)]
struct Limits { capacity: u8 }
impl Limits { const STANDARD: Self = Self { capacity: 8 }; }
struct Request { limits: Limits }
#[derive(Clone)] struct Layer { slots: u8 }
#[derive(Clone)] struct Engine { active: Layer, idle: Layer, reset: Layer }
fn admit(_: &u8, _: Limits) {}
fn advance(_: &mut u8, _: Request) {}
impl Engine {
    fn validate(&self) {
        admit(&self.active.slots, Limits::STANDARD);
        admit(&self.idle.slots, Limits::default());
        admit(&self.reset.slots, Limits::STANDARD);
    }
    fn run(&mut self, request: Request) {
        let Layer { slots } = &mut self.active;
        advance(slots, Request { limits: request.limits });
    }
    fn restore(&mut self, (limits, _): (Limits, u8)) {
        let mut next = self.clone();
        advance(&mut next.idle.slots, Request { limits });
        *self = next;
    }
}
impl Engine {
    fn replace(&mut self, other: Engine, limits: Limits) {
        let mut next = self.clone();
        next = other;
        advance(&mut next.reset.slots, Request { limits });
    }
}
struct Other { reset: Layer }
impl Other {
    fn play(&mut self, limits: Limits) {
        advance(&mut self.reset.slots, Request { limits });
    }
}
struct Owner { first: u8, second: u8 }
struct Wrapper(Owner);
impl std::ops::Deref for Wrapper {
    type Target = Owner;
    fn deref(&self) -> &Owner { &self.0 }
}
impl Wrapper {
    fn check(&self) { admit(&self.second, Limits::STANDARD); }
    fn play(&self, limits: Limits) { admit(&self.second, limits); }
}
struct Independent { slots: u8 }
impl Independent {
    fn reset(&self, limits: Limits) {
        admit(&self.slots, Limits::default());
        admit(&self.slots, limits);
    }
}
""",
    )
    check_review(
        tmp_path,
        rule="model-configuration-source",
        lines=FrozenList((11, 12, 17, 21)),
    )


def test_test_sequence_requires_a_decoded_suite_and_a_test(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""use serde::Deserialize;
#[derive(Deserialize)] struct Case { expected: Vec<u8> }
#[derive(Deserialize)] struct Suite { rows: Vec<Case> }
#[test]
fn loaded() {
    let suite: Suite = toml::from_str("rows=[]").unwrap();
    for row in &suite.rows { check(row); }
}
fn check(_: &Case) {}
#[test]
fn numbered() -> Result<(), toml::de::Error> {
    let suite: Suite = toml::from_str("rows=[]")?;
    for (_, row) in suite.rows.iter().enumerate() { check(row); }
    Ok(())
}
#[test]
fn checked() {
    let suite: Suite = toml::from_str("rows=[]").unwrap();
    assert!(!suite.rows.is_empty());
    for row in suite.rows { check(&row); }
}
fn ordinary() {
    let suite: Suite = toml::from_str("rows=[]").unwrap();
    for row in suite.rows { check(&row); }
}
#[test]
fn expected() {
    let row: Case = toml::from_str("expected=[]").unwrap();
    for byte in row.expected { assert_eq!(byte, 0); }
}
fn from_str(_: &str) -> Result<Suite, ()> { Ok(Suite { rows: Vec::new() }) }
#[test]
fn lookalike() {
    let suite = from_str("rows=[]").unwrap();
    for row in suite.rows { check(&row); }
}
#[test]
fn explicit() {
    let suite: Suite = toml::from_str("rows=[]").expect("suite");
    for row in suite.rows { check(&row); }
}
""",
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\ntoml = "1"\n'
    )
    check_review(
        tmp_path, rule="model-test-sequence", lines=FrozenList((7, 13, 40))
    )


def test_lookup_pairs_one_field_across_crates_in_one_build(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nresolver = "3"\nmembers = ["assets", "display"]\n'
    )
    assets = tmp_path / "assets"
    display = tmp_path / "display"
    crate(
        assets,
        source="""pub struct Table { pub rows: [(u8, Vec<u8>); 2] }
impl Table {
    pub fn accepted(&self, id: &u8) -> bool {
        self.rows.iter().find(|(key, data)| key == id && !data.is_empty()).is_some()
    }
}
pub struct Other { pub rows: [(u8, Vec<u8>); 2] }
pub struct Alternate { pub rows: Vec<(u8, Vec<u8>)> }
impl Alternate {
    #[cfg(feature = "strict")]
    pub fn check(&self, id: u8) -> bool {
        self.rows.iter().find(|(key, data)| *key == id && !data.is_empty()).is_some()
    }
    #[cfg(not(feature = "strict"))]
    pub fn read(&self, id: u8) -> bool {
        self.rows.iter().find(|(key, _)| *key == id).is_some()
    }
}
""",
    )
    _ = (assets / "Cargo.toml").write_text(
        MANIFEST.replace("example", "assets") + "\n[features]\nstrict = []\n"
    )
    crate(
        display,
        source="""use assets::Table;
use assets::Other;
pub struct Request { pub id: u8 }
pub fn render(t: &Table, r: Request) -> bool {
    t.rows.iter().find(|(key, _)| *key == r.id).is_some()
}
pub fn select(t: &Other, id: u8) -> bool {
    t.rows.iter().find(|(key, _)| *key == id).is_some()
}
pub fn priority(t: &Table, id: u8, enabled: bool) -> bool {
    t.rows.iter().find(|(key, _)| *key == id && enabled).is_some()
}
pub fn by_value(t: &Table, v: &Vec<u8>) -> bool {
    t.rows.iter().find(|(_, data)| data == v).is_some()
}
pub fn ordered(t: &Table, id: u8) -> bool {
    t.rows.iter().filter(|(key, _)| *key == id).next().is_some()
}
""",
    )
    _ = (display / "Cargo.toml").write_text(
        MANIFEST.replace("example", "display")
        + '\n[dependencies]\nassets = { path = "../assets" }\n'
    )
    check_review(
        tmp_path, rule="model-lookup-agreement", lines=FrozenList((4, 5))
    )
