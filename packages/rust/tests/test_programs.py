from pathlib import Path

from std.collections import FrozenList

from tests.crates import crate
from tests.test_resolved_fixtures import compiler_verdict, sites
from tests.test_traversal import check_review


def test_program_roles_require_different_instructions_in_the_same_builder(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""enum Step { Show(u8), Jump(usize), End }
use Step::{Jump as Again, End as Stop};
struct Script<T>(Vec<T>);
type Clip = Script<Step>;
struct Scene { pulse: Clip, splash: Clip }
struct Source;
impl Source {
    fn build(self, speed: u8, end: Step) -> Clip { Script(vec![Step::Show(speed), end]) }
}
fn other(end: Step) -> Clip { Script(vec![end]) }
fn scene() {
    let _ = Scene { pulse: Source.build(1, Again(0)), splash: Source.build(2, Stop) };
    let _ = Scene { pulse: Source.build(1, Stop), splash: Source.build(2, Stop) };
    let _ = Scene { pulse: Source.build(1, Again(0)), splash: Source.build(2, Again(1)) };
    let _ = Scene { pulse: Source.build(1, Again(0)), splash: other(Stop) };
}
struct Finite(Clip);
struct Looping(Clip);
struct Checked { pulse: Looping, splash: Finite }
fn checked() -> Checked {
    Checked { pulse: Looping(Source.build(1, Again(0))), splash: Finite(other(Stop)) }
}
struct Picture(u8);
struct Art { a: Picture, b: Picture }
fn render(_: Step) -> Picture { Picture(1) }
fn art() -> Art { Art { a: render(Again(0)), b: render(Stop) } }
""",
    )
    check_review(tmp_path, rule="model-program-roles", lines=FrozenList((12,)))


def test_restored_progress_tracks_the_previous_fields(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""#[derive(Clone, Copy)]
struct Cursor(u16);
enum State { Running { age: u16, show: Cursor }, Done }
use State::Running;
fn step(cursor: Cursor) -> Option<Cursor> { Some(cursor) }
fn advance(state: State, fixed: Cursor, frames: u16) -> Option<State> {
    let Running { age, show } = state else { return None };
    let _ = step(show).map(|next| Running { age: age.saturating_add(1), show: next });
    let _ = step(fixed).map(|next| Running { age: age.saturating_add(1), show: next });
    let _ = step(show).map(|next| Running { age: frames.wrapping_add(1), show: next });
    let _ = step(show).map(|_| Running { age: age.saturating_add(1), show });
    let _ = step(show).map(|next| Running { age: next.0, show: next });
    let _ = step(show).map(|next| Running { age: 0, show: next });
    step(show).map(|next| Running { age: age.wrapping_add(1), show: next })
}
fn rename(state: State) -> Option<State> {
    match state {
        Running { age: time, show: old } => {
            step(old).map(|show| Running { age: time.saturating_add(1), show })
        }
        State::Done => None,
    }
}
fn independent(a: State, b: State) -> Option<State> {
    let Running { age, .. } = a else { return None };
    let Running { show, .. } = b else { return None };
    step(show).map(|next| Running { age: age.saturating_add(1), show: next })
}
""",
    )
    check_review(
        tmp_path,
        rule="model-restored-progress",
        lines=FrozenList((8, 14, 19)),
    )


def test_bounded_constructors_must_reject_excess_or_name_truncation(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""type Items<T> = Vec<T>;
pub struct Group<T, const MAX: usize, const PAGE: usize>(Items<T>);
impl<T, const MAX: usize, const PAGE: usize> Group<T, MAX, PAGE> {
    pub fn new(xs: Items<T>) -> Option<Self> {
        if xs.len() > MAX { None } else { Some(Self(xs)) }
    }
    pub fn gathered(xs: impl IntoIterator<Item=T>) -> Self {
        Self(xs.into_iter().take(MAX).collect())
    }
    pub fn checked(xs: impl IntoIterator<Item=T>) -> Option<Self> {
        Self::new(xs.into_iter().take(MAX.saturating_add(1)).collect())
    }
    pub fn truncated(xs: impl IntoIterator<Item=T>) -> Self {
        Self(xs.into_iter().take(MAX).collect())
    }
    pub fn page(xs: impl IntoIterator<Item=T>) -> Self {
        Self(xs.into_iter().take(PAGE).collect())
    }
    pub fn finite(xs: [T; MAX]) -> Self {
        Self(xs.into_iter().take(MAX).collect())
    }
    pub fn limited(xs: impl Iterator<Item=T>) -> Self {
        Group(Iterator::take(xs, MAX).collect())
    }
    pub fn explicit(xs: Vec<T>) -> Option<Self> {
        if xs.len() > MAX { return None; }
        Some(Self(xs.into_iter().take(MAX).collect()))
    }
}
pub struct Free(Vec<u8>);
impl Free {
    pub fn gather(xs: Vec<u8>) -> Self { Self(xs.into_iter().take(4).collect()) }
}
const LIMIT: usize = 8;
pub struct Batch(Vec<u8>);
impl Batch {
    pub fn admit(xs: Vec<u8>) -> Result<Self, ()> {
        if xs.len() > LIMIT { return Err(()); }
        Ok(Self(xs))
    }
    pub fn load(xs: Vec<u8>) -> Self { Self(xs.into_iter().take(LIMIT).collect()) }
    pub fn sample(xs: Fake) -> Self { Self(xs.take(LIMIT).collect()) }
    pub fn small(xs: Vec<u8>) -> Self { Self(xs.into_iter().take(1).collect()) }
}
pub struct Fake;
impl Fake { fn take(self, _: usize) -> std::vec::IntoIter<u8> { vec![].into_iter() } }
pub struct Decoded(Vec<u16>);
impl Decoded {
    pub fn parse(bytes: Vec<u8>) -> Option<Self> {
        if bytes.len() > LIMIT { None } else { Some(Self(vec![])) }
    }
    pub fn sample(xs: Vec<u16>) -> Self { Self(xs.into_iter().take(LIMIT).collect()) }
}
pub struct Min(Vec<u8>);
impl Min {
    pub fn admit(xs: Vec<u8>) -> Option<Self> {
        if xs.len() < LIMIT { None } else { Some(Self(xs)) }
    }
    pub fn first(xs: Vec<u8>) -> Self { Self(xs.into_iter().take(LIMIT).collect()) }
}
pub struct Unchecked(Vec<u8>);
impl Unchecked {
    pub fn admit(xs: Vec<u8>) -> Option<Self> {
        if xs.len() > LIMIT { None } else { Some(()) };
        Some(Self(xs))
    }
    pub fn first(xs: Vec<u8>) -> Self { Self(xs.into_iter().take(LIMIT).collect()) }
}
""",
    )
    assert FrozenList(
        line
        for rule, line in sites(compiler_verdict(tmp_path))
        if rule == "bounded-truncation"
    ) == (8, 23, 41)
