from typing import Final
lazy from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import reported_findings
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from tests.crates import MANIFEST

TRAVERSALS: Final = """\
use std::collections::{HashMap as Table, HashSet, BTreeMap, BTreeSet};
type Index = Table<u8, u16>;
fn values(map: &Index) -> Vec<u16> {
    map.values().copied().collect()
}
fn keys<S: std::hash::BuildHasher>(map: Table<u8, u16, S>) -> Vec<u8> {
    map.into_keys().map(|n| n + 1).collect()
}
fn visits(map: &Index, set: &HashSet<u8>, output: &mut Vec<u8>) {
    for key in set { output.push(*key); }
    for (&key, _) in map { output.push(key); }
    let keys = map.keys();
    let _ = keys.copied().find(|id| *id != 0);
    let mut iter = set.iter();
    let _ = iter.next();
    let _ = map.iter().nth(1);
    let _ = set.iter().last();
    set.iter().for_each(|key| output.push(*key));
    output.extend(map.keys().copied());
    let _ = Vec::from_iter(map.values());
}
fn checks(map: &Index, set: &HashSet<u8>) {
    let _ = map.get(&3).into_iter().collect::<Vec<_>>();
    let _ = set.contains(&0);
    let _ = map.keys().filter(|id| **id > 0).count();
    let _ = map.values().any(|n| *n > 3);
    let _ = set.iter().all(|n| *n > 3);
    let _ = set.iter().min();
    let _ = map.keys().copied().collect::<BTreeSet<_>>();
    let _ = map.iter().collect::<BTreeMap<_, _>>();
    let _ = map.values().copied().collect::<HashSet<_>>();
}
struct HashMap;
impl HashMap { fn values(&self) -> std::ops::Range<u8> { 0..3 } }
fn other(map: &HashMap) -> Vec<u8> { map.values().collect() }
fn paired(set: &HashSet<u8>, ordered: &[u8]) {
    let _ = ordered.iter().zip(set.iter()).collect::<Vec<_>>();
    let _ = set.iter().take(2).collect::<BTreeSet<_>>();
    let _ = set.iter().chain(ordered).copied().collect::<Vec<_>>();
    let _ = ordered.iter().copied().collect::<Vec<_>>();
}
fn letters(set: HashSet<char>) -> String { set.into_iter().collect() }
"""
SORTING: Final = """\
use std::collections::HashSet;
fn sorted(set: &HashSet<u8>) -> Vec<u8> {
    let mut result: Vec<_> = set.iter().copied().collect();
    result.sort();
    result
}
fn unstable(set: HashSet<u8>) -> Vec<u8> {
    let mut result = set.into_iter().collect::<Vec<_>>();
    result.sort_unstable();
    result
}
fn partial(set: &HashSet<u8>) -> Vec<u8> {
    let mut result: Vec<_> = set.iter().copied().take(2).collect();
    result.sort();
    result
}
fn observed(set: &HashSet<u8>) -> Vec<u8> {
    let mut result: Vec<_> = set.iter().copied().collect();
    let _ = result.first();
    result.sort();
    result
}
fn another(set: &HashSet<u8>, other: &mut Vec<u8>) -> Vec<u8> {
    let result = set.iter().copied().collect();
    other.sort();
    result
}
fn numbered(set: &HashSet<u8>) -> Vec<(usize, u8)> {
    let mut result: Vec<_> = set.iter().copied().enumerate().collect();
    result.sort();
    result
}
mod custom {
    trait Sort { fn sort(&mut self); }
    impl Sort for Vec<u8> { fn sort(&mut self) {} }
    fn shadowed(set: &super::HashSet<u8>) -> Vec<u8> {
        let mut result: Vec<_> = set.iter().copied().collect();
        result.sort();
        result
    }
}
"""


def test_sequence_consumers_require_order_but_membership_does_not(
    tmp_path: Path,
) -> None:
    found = reported_findings(
        "rust",
        root=tmp_path / "project",
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST + "\n[workspace]\n",
            "src/lib.rs": TRAVERSALS + "mod sorting;\n",
            "src/sorting.rs": SORTING,
        }),
        rules=FrozenOrderedSet("hash-order"),
        tools=SUBPROCESSES,
    )
    visits = (4, 7, 10, 11, 13, 15, 16, 17, 18, 19, 20, 37, 38, 39, 42)
    sorting = (13, 18, 24, 29, 37)
    expected = FrozenList(
        *(f"src/lib.rs:{line}: hash-order" for line in visits),
        *(f"src/sorting.rs:{line}: hash-order" for line in sorting),
    )
    assert FrozenList.of(sorted(found)) == FrozenList.of(sorted(expected))
