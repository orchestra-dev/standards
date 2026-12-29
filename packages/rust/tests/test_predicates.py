from typing import Final
lazy from pathlib import Path

import pytest
from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import reported_findings
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from tests.crates import MANIFEST

PREDICATES: Final = FrozenOrderedSet[str](("bool-bound",))
ANSWERS: Final = """\
type Answer = bool;
fn is_empty(n: u8) -> bool { n == 0 }
fn has_room(n: u8, limit: u8) -> Answer {
    if n == 1 { return limit > 0; }
    match n {
        2 if limit > 1 => n < limit && !is_empty(n),
        3 => { if limit == 4 { is_empty(n) } else { n != limit } }
        4 => matches!(limit, 0..=4),
        _ => n > 0 || limit == 0,
    }
}
fn has_value(values: &[u8]) -> bool {
    values.iter().any(|n| match n { 0 => false, _ => *n > 1 })
}
fn accepts(value: bool) -> bool { value }
fn passes(n: u8) -> bool {
    let kept = match n { 0 => false, _ => n > 1 };
    if kept { return accepts(n < 2); }
    let _ = n > 0;
    if n == 3 { return is_empty(n).eq(&false); }
    if n == 4 { return is_empty(n).then_some(1).is_some(); }
    accepts(if kept { n != 0 } else { false })
}
fn wraps(n: u8) -> Option<bool> { Some(match n { 0 => false, _ => n > 1 }) }
fn is_ready(n: u8) -> bool { let é = n; if é == 0 { return é > 1; } é < 2 }
fn has_odd(values: &[u8]) -> bool { values.iter().any(|n| { return *n % 2 > 0; }) }
fn is_nested(n: u8) -> bool { if n == 0 { return ((n > 1)); } (n != 2) }
macro_rules! matches { ($n:expr, $pat:pat) => { true }; }
fn is_custom(n: u8) -> bool { if n == 4 { return matches!(n, 1); } false }
struct Check { ready: bool } fn build(v: u8) -> Check { Check { ready: v == 1 } }
"""
MASKS: Final = """\
type Bits = u16;
fn invert(mask: Bits) -> Bits { std::hint::black_box(!mask) }
fn clear(mask: i64, value: i64) -> i64 {
    let inverse = !mask;
    value & inverse
}
fn stored(value: bool) { let bit = Some(!value); }
struct Mask(u8);
impl std::ops::Not for Mask {
    type Output = u8;
    fn not(self) -> u8 { !self.0 }
}
fn custom(mask: Mask) -> u8 { std::hint::black_box(!mask) }
#[cfg(test)] type Mixed = bool;
#[cfg(not(test))] type Mixed = u8;
fn mixed(value: Mixed) { let result = Some(!value); }
#[cfg(any())]
fn unseen(mask: u8) -> u8 { std::hint::black_box(!mask) }
fn parens(n: u8) -> u8 { (!n) & 1 }
struct Flag;
impl std::ops::Not for Flag { type Output = bool; fn not(self) -> bool { true } }
fn is_negative(flag: Flag) -> bool { return std::hint::black_box(!flag); }
"""


@pytest.mark.parametrize(
    ("source", "lines"),
    FrozenList((
        (ANSWERS, (18, 30)),
        (MASKS, (7, 13, 16, 18, 22)),
    )),
)
def test_only_proven_answers_and_integer_complements_leave_the_check(
    tmp_path: Path,
    source: str,
    lines: OrderedSequence[int],
) -> None:
    retained = reported_findings(
        "rust",
        root=tmp_path / "project",
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST + "\n[workspace]\n",
            "src/lib.rs": source,
        }),
        rules=PREDICATES,
        tools=SUBPROCESSES,
    )
    expected = FrozenList(f"src/lib.rs:{line}: bool-bound" for line in lines)
    assert FrozenList(sorted(retained)) == FrozenList(sorted(expected))


@pytest.mark.parametrize(
    "order", FrozenList(("mod bits; mod flag;", "mod flag; mod bits;"))
)
def test_repeated_sites_keep_each_predicate_finding(
    tmp_path: Path,
    order: str,
) -> None:
    retained = reported_findings(
        "rust",
        root=tmp_path / "project",
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST + "\n[workspace]\n",
            "src/lib.rs": order,
            "src/bits.rs": '#[path = "shared.rs"] mod shared; type Value = u8;',
            "src/flag.rs": (
                "macro_rules! matches { ($n:expr, $pat:pat) => { true }; }\n"
                '#[path = "shared.rs"] mod shared; type Value = bool;'
            ),
            "src/shared.rs": (
                "fn check(v: super::Value) { let x = Some(!v); }\n"
                "fn is_ready(n: u8) -> bool { return std::hint::black_box(matches!(n, 1)); }\n"
                "fn mask(n: u8) -> u8 { std::hint::black_box(!n) }\n"
            ),
        }),
        rules=PREDICATES,
        tools=SUBPROCESSES,
    )
    assert FrozenList(sorted(retained)) == FrozenList((
        "src/shared.rs:1: bool-bound",
        "src/shared.rs:2: bool-bound",
        "src/shared.rs:3: bool-bound",
    ))
