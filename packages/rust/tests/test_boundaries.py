from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std.collections import FrozenList

from tests.crates import MANIFEST, crate
from tests.test_resolved_fixtures import compiler_verdict, sites


def test_tuples_count_nested_values_and_the_receiver(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""pub struct Point { pub x: u8, pub y: u8 }
impl Point {
    pub fn wide(&self, a: u8, b: (u8, (u8, u8))) {}
    pub fn narrow(&self, a: u8, b: (u8, u8)) {}
    pub fn named(&self, a: u8, b: Point, c: Point) {}
}
impl From<(u8,u8,u8,u8,u8)> for Point {
    fn from(t: (u8,u8,u8,u8,u8)) -> Self { Self { x: t.0, y: t.1 } }
}
""",
    )
    verdict = compiler_verdict(tmp_path)
    assert sites(verdict) == (("tuple-arguments", 3),)
    (finding,) = verdict.findings
    assert "5 inputs" in finding.message


def test_complete_pairs_and_total_indexing(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""use enum_map::{Enum, EnumMap};
#[derive(Enum)] pub enum Side { Left, Right }
pub fn side(values: &EnumMap<Side, u8>, key: Side) -> u8 { values[key] }
pub fn at(values: &[u8], index: usize) -> u8 { values[index] }
pub fn pairs(a: &[u8], b: &[u8], c: &[u8]) {
    let _ = Some(1).zip(Some(2));
    let _ = [1, 2].iter().zip([3, 4]).zip([5, 6]);
    let _ = std::iter::zip([1, 2], [3, 4]);
    let _ = [1, 2].iter().zip([3]);
    let _ = a.iter().zip(b);
    assert_eq!(a.len(), b.len());
    for _ in a.iter().zip(b) {}
    assert_eq!(a.len(), c.len());
    let _ = a.iter().zip(b);
    assert_eq!(a.len(), b.len());
    let _ = a.iter().skip(1).zip(b);
    assert_eq!(a.len(), b.len());
    let _ = c.len();
    let _ = std::iter::zip(a, b);
}
pub fn equal<const N: usize>(a: &mut [u8; N], b: &[u8; N]) {
    let _ = a.iter_mut().zip(b);
}
pub fn unknown<const N: usize, const M: usize>(a: &[u8; N], b: &[u8; M]) {
    let _ = a.iter().zip(b);
}
pub fn optional(a: Option<u8>, b: Option<u8>) { let _ = Option::zip(a, b); }
pub fn partial(map: &std::collections::BTreeMap<usize, u8>) -> u8 { map[&0] }
pub enum Manual { One }
impl Enum for Manual {
    const LENGTH: usize = 1;
    fn from_usize(_: usize) -> Self { Self::One }
    fn into_usize(self) -> usize { 0 }
}
impl<V> enum_map::EnumArray<V> for Manual { type Array = [V; 1]; }
pub fn manual(map: &EnumMap<Manual, u8>) -> u8 { map[Manual::One] }
""",
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST + '\n[dependencies]\nenum-map = "2"\n'
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        (rule, line)
        for rule, line in sites(verdict)
        if rule in {"construct-expr-index", "zip-pairs-by-position"}
    ) == (
        ("construct-expr-index", 4),
        ("zip-pairs-by-position", 9),
        ("zip-pairs-by-position", 10),
        ("zip-pairs-by-position", 12),
        ("zip-pairs-by-position", 14),
        ("zip-pairs-by-position", 16),
        ("zip-pairs-by-position", 19),
        ("zip-pairs-by-position", 25),
        ("construct-expr-index", 28),
        ("construct-expr-index", 36),
    )
