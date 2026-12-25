from pathlib import Path

from std.collections import FrozenList

from tests.crates import crate
from tests.test_resolved_fixtures import compiler_verdict, sites
from tests.test_traversal import check_review


def test_constant_fallback_requires_a_constant_input_path(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""use core::num::NonZeroU16 as Frames;
use Option::{Some as Valid, None as Invalid};
const FIRST: Frames = Frames::MIN;
const fn row(n: u16) -> Frames {
    match Frames::new(n) { Valid(value) => value, Invalid => FIRST }
}
pub const TABLE: [Frames; 2] = [row(5), row(0)];
pub static STATIC: Frames = match Frames::new(0) {
    None => Frames::MIN, Some(n) => n,
};
struct Hold(u8);
impl Hold {
    const ONE: Self = Hold(1);
    const fn new(n: u8) -> Result<Self, ()> {
        if n == 0 { Err(()) } else { Ok(Self(n)) }
    }
    const VALUE: Self = match Self::new(0) { Ok(n) => n, Err(_) => Self::ONE };
}
pub const CHECKED: Frames = Frames::new(9).expect("positive duration");
pub const ABSENT: Frames = match optional() { Some(n) => n, None => FIRST };
const fn optional() -> Option<Frames> { None }
pub const fn runtime(n: u16) -> Frames {
    match Frames::new(n) { Some(value) => value, None => FIRST }
}
pub fn input(n: u16) -> Frames { runtime(n) }
pub const EXPLICIT: Frames = match 0 {
    0 => FIRST, n => Frames::new(n).expect("nonzero"),
};
pub const DIFFERENT: Frames = match Frames::new(1) {
    Some(_) => Frames::MAX, None => FIRST,
};
pub const CLAMPED: Frames = Frames::new(4).expect("positive").saturating_add(1);
pub const GOOD_TODAY: Frames = match Frames::new(7) { Some(n) => n, None => FIRST };
pub const GUARDED: Frames = match Frames::new(7) {
    Some(n) if n.get() > 3 => n,
    Some(_) | None => FIRST,
};
struct Lookup;
impl Lookup {
    const fn new(_: u16) -> Option<Frames> { None }
}
pub const OTHER: Frames = match Lookup::new(0) { Some(n) => n, None => FIRST };
pub const TYPED: Frames = row_checked(FIRST);
const fn row_checked(delay: Frames) -> Frames { delay }
""",
    )
    assert FrozenList(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "constant-fallback"
    ) == (5, 8, 17, 33)


def test_transition_pairs_require_consistent_callers(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""pub enum Phase { Playing(u8), Locked, Released }
pub enum Effect { Stand, Release }
use Phase::{Locked, Released};
use Effect::{Stand, Release};
pub struct Turn { phase: Phase, effect: Option<Effect> }
fn finish(n: u8, action: Effect, next: Phase) -> Turn {
    Turn { phase: next, effect: Some(action) }
}
pub fn battle() -> Turn { finish(1, Stand, Locked) }
pub fn watch() -> Turn { finish(2, Release, Released) }
pub fn repeat() -> Turn { finish(3, Stand, Locked) }
fn independent(action: Effect, next: Phase) -> Turn {
    Turn { phase: next, effect: Some(action) }
}
pub fn independent_calls() {
    independent(Stand, Locked);
    independent(Release, Released);
    independent(Stand, Released);
}
fn partial(action: Effect, next: Phase) -> Turn {
    Turn { phase: next, effect: Some(action) }
}
pub fn dynamic(action: Effect) {
    partial(Stand, Locked);
    partial(Release, Released);
    partial(action, Released);
}
pub fn observe(action: Effect, next: Phase) {}
pub fn observations() { observe(Stand, Locked); observe(Release, Released); }
pub enum Finish { LockBattle, Release }
impl Finish {
    pub fn issue(self) -> Turn {
        match self {
            Self::LockBattle => Turn { phase: Locked, effect: Some(Stand) },
            Self::Release => Turn { phase: Released, effect: Some(Release) },
        }
    }
}
""",
    )
    check_review(tmp_path, rule="model-transition", lines=FrozenList((6,)))


def test_cycle_search_tracks_the_iterator_and_bound(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""pub fn search(items: &[u8], key: u8) {
    let _ = items.iter().cycle().skip_while(|&&v| v != key).nth(1);
    let stream = items.iter().cycle();
    let _ = stream.copied().position(|v| v == key);
    let _ = Iterator::find(&mut Iterator::cycle(items.iter()), |&&v| v == key);
    let _ = items.iter().cycle().take(9).find(|&&v| v == key);
    let _ = items.iter().cycle().nth(10);
    let _ = items.iter().chain(items.iter().take(1)).skip_while(|&&v| v != key).nth(1);
    let _ = items.iter().take(3).cycle().find(|&&v| v == key);
    let _ = items.iter().cycle().skip_while(|&&v| v != key).take(1);
    let _ = items.iter().cycle().any(|&v| v == key);
    let _ = items.iter().cycle().all(|&v| v == key);
    let _ = items.iter().cycle().find_map(|&v| v.checked_sub(key));
    let _ = items.iter().cycle().take(3).any(|&v| v == key);
    let _ = items.iter().cycle().take(5);
}
pub struct Menu;
impl Menu {
    fn cycle(self) -> Self { self }
    fn find(self, key: u8) {}
    pub fn step(self) { self.cycle().find(3); }
}
pub struct Source;
impl Source {
    fn cycle(self) -> core::ops::Range<u8> { 0..3 }
    pub fn step(self) { let _ = self.cycle().find(|&n| n == 2); }
}
""",
    )
    check_review(
        tmp_path,
        rule="model-cycle-search",
        lines=FrozenList((2, 4, 5, 9, 10, 11, 12, 13)),
    )
