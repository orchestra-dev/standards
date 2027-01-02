from pathlib import Path

from checks.base.values import reason_of
from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from tests.crates import MANIFEST


def repeated(
    root: Path,
    source: str,
    *,
    shared: str = "",
) -> OrderedSequence[int | None]:
    project = tracked_project(
        root / "project",
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
            "src/shared.rs": shared,
        }),
    )
    verdict = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert reason_of(verdict.status) is None
    return FrozenList.of(
        row.line
        for row in verdict.findings
        if row.rule == "repeated-function-or-chain"
    )


def test_repeated_predicates_need_a_common_input_type(tmp_path: Path) -> None:
    source = """struct First;
struct Second;
struct Third;
struct Fourth;
struct Fifth;
struct Accept<T>(T);
impl<T> Accept<T> { fn holds(&self, _: T) -> bool { true } }
fn matches(a: Accept<First>, b: Accept<Second>, c: Accept<Third>, d: Accept<Fourth>, e: Accept<Fifth>) {
    let _ = a.holds(First) && b.holds(Second) && c.holds(Third) && d.holds(Fourth) && e.holds(Fifth);
    let _ = a.holds(First) || b.holds(Second) || c.holds(Third) || d.holds(Fourth);
    let _ = a.holds(First) && a.holds(First) && a.holds(First) && a.holds(First);
    let _ = a.holds(First) && b.holds(Second) && b.holds(Second) && b.holds(Second) && b.holds(Second);
}
type AlsoFirst = First;
fn choices(a: Option<First>, b: Option<&Second>, c: Option<Third>, d: Option<AlsoFirst>) {
    let _ = a.is_none() && b.is_none() && c.is_none() && c.is_none();
    let _ = a.is_some() || b.is_some() || c.is_some() || c.is_some();
    let _ = a.is_some() || a.is_some() || d.is_some() || d.is_some();
    let _ = a.is_none() && a.is_none() && d.is_none() && d.is_none() && b.is_none();
}
fn unknown<T>(a: Option<T>, b: Option<First>) {
    let _ = a.is_some() || b.is_some() || a.is_some() || b.is_some();
}
fn nested(a: Option<Vec<First>>, b: Option<Vec<Second>>) {
    let _ = a.is_some() || b.is_some() || a.is_some() || b.is_some();
}
fn free(a: u8, b: u8, c: u8, d: u8) -> bool {
    odd(a) || odd(b) || odd(c) || odd(d)
}
fn odd(n: u8) -> bool { n % 2 == 1 }
"""
    assert repeated(tmp_path, source) == (11, 12, 18, 19, 22, 25, 28)


def test_repeated_predicates_need_agreement(tmp_path: Path) -> None:
    source = """struct First;
#[cfg(test)] struct Second;
#[cfg(not(test))] struct Second;
struct Other;
#[cfg(test)] type Changed = Other;
#[cfg(not(test))] type Changed = First;
fn choices(a: Option<First>, b: Option<Second>, c: Option<Changed>, d: Option<Other>) {
    let _ = a.is_none() && b.is_none() && a.is_none() && b.is_none();
    let _ = a.is_none() && c.is_none() && a.is_none() && c.is_none();
    let _ = a.is_none() && d.is_none() && a.is_none() && d.is_none();
}
mod shared;
#[path="shared.rs"] mod again;
"""
    shared = """use super::{First, Other};
fn both(a: Option<First>, b: Option<Other>) {
    let _ = a.is_none() && b.is_none() && a.is_none() && b.is_none();
}
"""
    assert repeated(tmp_path, source, shared=shared) == (8, 9, 3)


def test_same_spelling_does_not_establish_one_predicate(tmp_path: Path) -> None:
    source = """struct A;
struct B;
trait Valid { fn valid(&self) -> bool; }
impl<T> Valid for Option<T> { fn valid(&self) -> bool { true } }
struct Wrapper<T>(Option<T>);
impl<T> std::ops::Deref for Wrapper<T> {
    type Target = Option<T>;
    fn deref(&self) -> &Self::Target { &self.0 }
}
macro_rules! value { () => { None::<A> } }
fn choices(a: Option<A>, b: Option<B>, c: Wrapper<A>, d: Wrapper<B>) {
    let _ = a.valid() && b.valid() && a.valid() && b.valid();
    let _ = c.is_some() || b.is_some() || a.is_some() || d.is_some();
    let _ = a.is_none() && b.is_none() && a.is_none() && value!().is_none();
    let _ = a.is_none() && b.is_none() && a.is_none() && b.is_none();
}
"""
    assert repeated(tmp_path, source) == (12, 13, 14)
