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
    pub fn wide(&self, a: u8, b: (u8, (u8, u8), u8, u8)) {}
    pub fn narrow(&self, a: u8, b: (u8, u8, u8, u8)) {}
    pub fn named(&self, a: u8, b: Point, c: Point) {}
}
impl From<(u8,u8,u8,u8,u8,u8,u8)> for Point {
    fn from(t: (u8,u8,u8,u8,u8,u8,u8)) -> Self { Self { x: t.0, y: t.1 } }
}
""",
    )
    verdict = compiler_verdict(tmp_path)
    assert sites(verdict) == (("tuple-arguments", 3),)
    (finding,) = verdict.findings
    assert "7 inputs" in finding.message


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
#[derive(Enum)] pub struct Pair(Side, Side);
pub fn product(map: &EnumMap<Pair,u8>, key: Pair) -> u8 { map[key] }
pub fn byte(map: &EnumMap<u8,u8>, key: u8) -> u8 { map[key] }
#[derive(Enum)] pub struct Unverified(Manual);
pub fn nested(map: &EnumMap<Unverified,u8>, key: Unverified) -> u8 { map[key] }
const MIDDLE: usize = 2 - 1;
pub fn indices(a: &[u8; 3], i: usize, s: &[u8]) {
    let _ = (a[1], a[MIDDLE]);
    let _ = a[i];
    let _ = s[1];
    let _ = a.iter().cloned().map(u16::from).zip(a);
    let _ = a.iter().copied().zip(a);
    let _ = a.iter().rev().zip(a);
    let _ = a.iter().filter(|_| true).zip(a);
    let mut it = a.iter();
    it.next();
    let _ = it.copied().zip(a);
}
fn generic<K: enum_map::EnumArray<u8>>(map: &EnumMap<K, u8>, key: K) -> u8 {
    map[key]
}
fn comparisons(a: &[u8], b: &[u8]) {
    let _ = a.iter().zip(0u16..);
    let _ = (1..=usize::MAX).zip(b);
    let _ = a.iter().zip(b).all(|(x, y)| x == y);
    let _ = a.iter().zip(b).position(|(x, y)| y != x);
    let _ = a.iter().zip(b).all(|(x, _)| *x == 0);
}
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
        ("construct-expr-index", 45),
        ("construct-expr-index", 46),
        ("zip-pairs-by-position", 49),
        ("zip-pairs-by-position", 50),
        ("zip-pairs-by-position", 53),
        ("zip-pairs-by-position", 63),
    )
