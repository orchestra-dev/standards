from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence

from standards_rust.languages.resolved import AnalysisMode, analysed
from tests.compiler import fixture_driver
from tests.crates import crate
from tests.test_resolved_fixtures import compiler_verdict, sites


def test_exhaustive_traversal_checks_membership_once(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""#[derive(Clone, Copy)]
pub enum Group { A, B, C }
use Group::{A, B, C};
type Key = Group;
impl Group {
    pub const ALL: [Self; 3] = [Self::C, Self::A, Self::B];
    pub const ALL_BY_TURN: &[Self] = &[Self::C, Self::B];
    pub const PRIORITY: [Self; 2] = [Self::A, Self::B];
    pub const PLAY_ORDER: [Self; 3] = [Self::A, Self::B, Self::A];
}
pub const ALL: [Key; 3] = [A, Key::A, C];
mod extra { use super::*; pub const ALL: &[Group] = &[A, B, C, B]; }
mod empty { use super::*; pub const ALL: [Group; 0] = []; }
mod ordered { use super::*; pub const ALL: &[Group] = &[B, C, A]; }
mod other { pub const ALL: &[u8] = &[0, 0]; }
mod repeated { use super::*; pub const ALL: [Group; 3] = [B; 3]; }
pub enum Task { Read(u8), Stop }
impl Task { pub const ALL: [Self; 1] = [Self::Stop]; }
#[non_exhaustive] pub enum Open { Left, Right }
impl Open { pub const ALL: [Self; 1] = [Self::Left]; }
pub enum Port { Red = 10, Blue = 20 }
impl Port { pub const ALL: [Self; 1] = [Self::Blue]; }
mod added { pub enum Key { A, B, New } pub const ALL: [Key; 2] = [Key::B, Key::A]; }
mod computed { use super::*; const fn key() -> Key { A } pub const ALL: [Key; 3] = [key(), B, A]; }
pub const IN_TURN_ORDER: [Group; 2] = [A, C];
pub const MENU_ORDER: [Group; 3] = [C, B, A];
""",
    )
    verdict = compiler_verdict(tmp_path)
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "exhaustive-traversal"
    ) == (7, 11, 12, 13, 16, 22, 23, 24)
    assert any(
        row.line == 11
        and "repeated A" in row.message
        and "missing B" in row.message
        for row in verdict.findings
    )
    check_review(tmp_path, rule="model-traversal", lines=FrozenList((9, 25)))


def test_ordered_priority_reviews_only_first_match(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""use std::collections::BTreeSet;
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Key { A, B, C }
use Key::{A, B, C};
pub fn select(keys: &BTreeSet<Key>, other: &BTreeSet<Key>) {
    let _ = match (keys.contains(&A), keys.contains(&B), keys.contains(&C)) {
        (true, _, _) => 1, (false, true, _) => 2,
        (false, false, true) => 3, (false, false, false) => 0,
    };
    let _ = match (keys.contains(&A), keys.contains(&B), keys.contains(&C)) {
        (true, true, _) => 1, (false, true, _) => 2,
        (_, _, true) => 3, _ => 0,
    };
    let _ = match (keys.contains(&A), other.contains(&B), keys.contains(&C)) {
        (true, _, _) => 1, (false, true, _) => 2,
        (false, false, true) => 3, (false, false, false) => 0,
    };
    let _ = match (keys.contains(&A), keys.contains(&B), keys.contains(&C)) {
        (true, _, _) if other.is_empty() => 1, (_, true, _) => 2,
        (_, _, true) => 3, _ => 0,
    };
    let _ = [A, B, C].into_iter().find(|key| keys.contains(key));
}
pub struct Pressed;
impl Pressed { fn contains(&self, k: Key) -> bool { matches!(k, A) } }
pub fn local(keys: Pressed) -> u8 {
    match (keys.contains(A), keys.contains(B), keys.contains(C)) {
        (true, _, _) => 1, (_, true, _) => 2, (_, _, true) => 3, _ => 0,
    }
}
""",
    )
    check_review(
        tmp_path, rule="model-ordered-priority", lines=FrozenList((6, 27))
    )


def test_shared_progression_requires_the_same_sequence(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""pub enum Step { First, Next, Last }
pub enum State { Rise(Step), Fall(Step), High, Low }
use State::{Rise, Fall, High, Low};
use Step::{First, Next, Last};
pub fn shared(s: State) -> State {
    match s {
        Rise(First) => Rise(Next), Rise(Next) => Rise(Last),
        Rise(Last) => High,
        Fall(Next) => Fall(Last), Fall(First) => Fall(Next),
        Fall(Last) | Low => Low, High => High,
    }
}
pub fn reversed(s: State) -> State {
    match s {
        Rise(First) => Rise(Next), Rise(Next) => Rise(Last),
        Rise(Last) => High,
        Fall(Last) => Fall(Next), Fall(Next) => Fall(First),
        Fall(First) | Low => Low, High => High,
    }
}
pub fn guarded(s: State, n: u8) -> State {
    match s {
        Rise(First) => Rise(Next), Rise(Next) => Rise(Last),
        Fall(First) if n > 0 => Fall(Next), Fall(Next) => Fall(Last),
        _ => Low,
    }
}
pub fn cycle(s: State) -> State {
    match s {
        Rise(First) => Rise(Next), Rise(Next) => Rise(First),
        Fall(First) => Fall(Next), Fall(Next) => Fall(First),
        _ => Low,
    }
}
""",
    )
    check_review(
        tmp_path, rule="model-shared-progression", lines=FrozenList((6,))
    )


def check_review(
    project: Path,
    *,
    rule: str,
    lines: OrderedSequence[int],
) -> None:
    inventory = analysed(
        real(project, tools=SUBPROCESSES),
        mode=AnalysisMode.INVENTORY,
        prebuilt=fixture_driver(),
    )
    reports = ok(inventory > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet(
        row.site.line
        for report in reports
        for row in report.findings
        if row.rule == rule
    ) == FrozenOrderedSet(lines)
    assert all(found != rule for found, _ in sites(compiler_verdict(project)))
