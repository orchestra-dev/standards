from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet

from standards_rust.languages.resolved import AnalysisMode, analysed
from tests.compiler import fixture_driver
from tests.crates import crate


def test_shared_const_widening(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""\
pub const fn widen(value: u16) -> usize { value as usize }
pub const fn signed(value: u8) -> i16 { value as i16 }
pub const fn narrow(value: u32) -> u8 { value as u8 }
pub const fn wrap(value: i16) -> usize { value as usize }
pub const fn too_wide(value: u32) -> usize { value as usize }
pub const fn mixed(value: u16) -> usize { (value as usize) + 1 }
pub fn runtime(value: u16) -> usize { value as usize }
const fn local(value: u16) -> usize { value as usize }
pub fn usual(value: u16) -> usize { usize::from(value) }
mod inner {
    pub const fn private(n: u8) -> u16 { n as u16 }
    pub const fn exported(n: u8) -> u16 { n as u16 }
}
pub use inner::exported;
macro_rules! narrow { ($v:expr) => { $v as u8 }; }
pub fn first(v: u16) -> u8 { narrow!(v) }
pub fn second(v: u32) -> u8 { narrow!(v) }
""",
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    inventory = analysed(
        given, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver()
    )
    reports = ok(inventory > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet.of(
        (row.rule, row.site.line)
        for report in reports
        for row in report.findings
        if row.rule in {"const-widening", "construct-expr-cast"}
    ) == FrozenOrderedSet(
        ("const-widening", 1),
        ("const-widening", 2),
        *(("construct-expr-cast", line) for line in range(3, 9)),
        ("construct-expr-cast", 11),
        ("const-widening", 12),
        ("construct-expr-cast", 15),
    )


def test_model_review_distinguishes_fixed_keys_and_repeated_choices(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""\
#[derive(Clone, Copy, PartialEq)]
pub enum Key { A, B }
impl Key {
    fn one(self) -> u8 { 1 }
    fn two(self) -> u8 { 2 }
}
fn take(x: u8, y: u8) {}
pub fn split(k: Key) { take(k.one(), k.two()); }
pub fn separate(k: Key, other: Key) { take(k.one(), other.two()); }
pub struct Row { key: Key }
pub fn lookup(rows: &[Row], k: Key) -> Option<&Row> { rows.iter().find(|row| row.key == k) }
pub fn priority(rows: &[Row]) -> Option<&Row> { rows.iter().find(|row| row.key.one() > 0) }
pub struct Claim { steps: Vec<u8>, results: Vec<u16> }
pub struct Cases { a: Option<u8>, b: Option<String> }
pub struct Name(pub String);
pub struct Identity(String);
pub fn read(n: Name) -> Result<u16, std::num::ParseIntError> { n.0.parse() }
pub struct Timer(u16);
impl Timer {
    pub fn step(&self) -> u16 { self.0.wrapping_sub(1) }
    pub fn cool(&self) -> u16 { self.0.saturating_sub(1) }
}
pub fn valid(row: Row, n: u8) -> bool {
    let derived = if n > 0 { Key::A } else { Key::B };
    row.key == derived
}
""",
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    inventory = analysed(
        given, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver()
    )
    reports = ok(inventory > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    assert FrozenOrderedSet.of(
        (row.rule, row.site.line)
        for report in reports
        for row in report.findings
        if row.rule.startswith("model-")
    ) == FrozenOrderedSet(
        ("model-split-choice", 8),
        ("model-parallel-sequences", 13),
        ("model-optional-cases", 14),
        ("model-text-identity", 15),
        ("model-encoded-field", 17),
        ("model-quantity-limits", 21),
        ("model-derived-field", 25),
    )


def test_cast_syntax_only_yields_at_the_proven_site(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
pub const fn safe(value: u8) -> usize { value as usize }
pub const fn narrow(value: u16) -> u8 { value as u8 }
pub const fn inline(value: u8) -> usize { (value as usize) + 3 }
#[cfg(any())] pub fn unseen(value: u16) -> u8 { value as u8 }
""",
    )
    given = real(project, tools=SUBPROCESSES)
    verdict = shells.checked("rust", check="rules", given=given)
    assert FrozenList.of(
        item.line
        for item in verdict.findings
        if item.rule == "construct-expr-cast"
    ) == (2, 3, 4)
