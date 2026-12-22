from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet

from standards_rust.languages.resolved import AnalysisMode, analysed
from tests.crates import crate
from tests.test_resolved_fixtures import compiler_verdict, sites


def test_quantity_mapping_and_positional_access(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""#[derive(Clone, Copy)]
pub enum Pace { Rest, Walk, Run }
impl Pace {
    const ALL: [Self; 3] = [Self::Rest, Self::Walk, Self::Run];
}
type Speed = Pace;
const BY_LOAD: [Pace; 3] = [Pace::Walk, Pace::Rest, Pace::Run];
struct Load(u8);
impl Load { fn get(&self) -> u8 { self.0 } }
const DEFAULT: Pace = Pace::Walk;
pub fn choose(n: Load, position: usize) {
    let _ = Pace::ALL.get(usize::from(n.get())).copied().unwrap_or(Pace::Walk);
    let _ = Speed::ALL.get(usize::from(n.get())).copied().unwrap_or(DEFAULT);
    let _ = Pace::ALL.get(position).copied().unwrap_or(Pace::Walk);
    let _ = Pace::ALL.get(usize::from(n.get())).copied();
    let _ = BY_LOAD.get(usize::from(n.get())).copied().unwrap_or(DEFAULT);
    let _ = match n.get() { 0 => Pace::Rest, 2 => Pace::Run, _ => Pace::Walk };
    let _ = Pace::ALL.get(usize::from(n.get())).copied().unwrap_or_else(|| Pace::Walk);
}
const ALL: [Pace; 3] = [Pace::Rest, Pace::Rest, Pace::Run];
pub fn repeated(n: Load) -> Pace { ALL.get(usize::from(n.get())).copied().unwrap_or(DEFAULT) }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "explicit-mapping"
    ) == (12, 13)


def test_grouped_payload_and_distinct_variants(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""#[derive(Clone, Copy)]
pub enum Step {
    Send { before: u8, after: u8 },
    Hold { before: u8, after: u8 },
    Skip { before: u8, after: u16 },
    Done,
}
use Step::{Send, Hold, Skip};
pub struct Run { step: Step, other: Step }
pub fn advance(run: Run) {
    match run.step {
        Send { before, after } | Hold { before, after } => {
            if matches!(run.step, Hold { .. }) { consume(before, after) }
        }
        _ => {}
    }
    match run.step {
        Send { before, after } | Hold { before, after } => {
            if matches!(run.other, Hold { .. }) { consume(before, after) }
        }
        _ => {}
    }
}
fn consume(a: u8, b: u8) {}
pub fn next(step: Step) {
    match step {
        Send { before, after } | Hold { before, after } => {
            if std::matches!(step, Send { .. }) { consume(before, after) }
        }
        _ => {}
    }
    match step {
        Send { before, .. } | Skip { before, .. } => {
            if matches!(step, Send { .. }) { consume(before, 0) }
        }
        _ => {}
    }
    match step {
        Send { before, after } | Hold { before, after } => {
            if matches!(step, Send { before: 0, .. }) { consume(before, after) }
        }
        _ => {}
    }
    match step {
        Send { before, after } | Hold { before, after } => {
            let step = Step::Done;
            if matches!(step, Hold { .. }) { consume(before, after) }
        }
        _ => {}
    }
}
pub fn later(step: Step) {
    match step {
        Send { before, after } | Hold { before, after } => {
            let later = || matches!(step, Hold { .. });
            if later() { consume(before, after) }
        }
        _ => {}
    }
}
pub fn change(mut step: Step) {
    match step {
        Send { before, after } | Hold { before, after } => {
            step = Step::Done;
            if matches!(step, Hold { .. }) { consume(before, after) }
        }
        _ => {}
    }
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "shared-payload"
    ) == (12, 27)


def test_keyed_record_review_tracks_owner_and_key(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""use std::collections::{BTreeMap, HashMap};
type Values = BTreeMap<u8, u16>;
pub struct Config { length: Values, speed: Values }
pub fn paired(c: &Config, key: u8) -> u16 {
    let length = c.length[&key];
    length.min(c.speed[&key])
}
pub fn separate(c: &Config, other: &Config, a: u8, b: u8) {
    let _ = c.length.get(&a);
    let _ = other.speed.get(&a);
    let _ = c.speed.get(&b);
    let _ = c.length.get(&a);
}
pub struct Mixed { length: Values, speed: HashMap<u8, u16> }
pub fn shared(c: &Mixed, key: u8) {
    let _ = c.length.get(&key);
    let _ = c.speed.get(&key);
}
pub struct Row { length: u16, speed: u16 }
pub fn one(rows: &BTreeMap<u8, Row>, key: u8) -> u16 {
    let row = &rows[&key];
    row.length.min(row.speed)
}
pub struct Separate { a: Vec<u8>, b: Vec<u8> }
pub fn sequences(rows: &Separate, index: usize) {
    let _ = rows.a.get(index);
    let _ = rows.b.get(index);
}
pub struct Counts { a: BTreeMap<u8, u16>, b: BTreeMap<u16, u16> }
pub fn different(c: &Counts, small: u8, big: u16) {
    let _ = c.a.get(&small);
    let _ = c.b.get(&big);
}
pub struct Table;
impl Table { fn get(&self, key: u8) -> u16 { 0 } }
pub struct Pair { a: Table, b: Table }
pub fn unrelated(pair: &Pair, key: u8) {
    let _ = pair.a.get(key);
    let _ = pair.b.get(key);
}
""",
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    inventory = analysed(given, mode=AnalysisMode.INVENTORY)
    reports = ok(inventory > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet(
        row.site.line
        for report in reports
        for row in report.findings
        if row.rule == "model-keyed-record"
    ) == FrozenOrderedSet((6, 17))
    assert all(
        rule != "model-keyed-record"
        for rule, _ in sites(compiler_verdict(tmp_path))
    )
