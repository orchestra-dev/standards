from pathlib import Path

from std.collections import FrozenList

from tests.crates import crate
from tests.test_resolved_fixtures import compiler_verdict, sites
from tests.test_traversal import check_review


def test_thresholds_follow_the_comparison_and_the_evaluated_field(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""struct Band { cost: u8, limit: i16 }
const fn band(n: i16) -> Band { Band { cost: 0, limit: n } }
const UP: &[Band] = &[band(-4), band(0), band(8)];
const DOWN: [Band; 2] = [band(8), band(-4)];
const SAME: [Band; 2] = [band(4 + 4), band(8)];
#[derive(Clone, Copy)] struct Input(i16);
impl Input {
    const fn get(self) -> i16 { self.0 }
    fn varying(&self) -> i16 { self.0 }
}
fn step(n: i16, input: Input, rows: &[Band]) {
    let _ = UP.iter().find(|b| n < b.limit);
    let _ = UP.iter().find(|b| b.limit >= n);
    let _ = DOWN.iter().find(|b| n >= b.limit);
    let _ = DOWN.iter().find(|b| b.limit < n);
    let _ = SAME.iter().find(|b| n <= b.limit);
    let _ = DOWN.iter().find(|b| input.get() < b.limit);
    let _ = UP.iter().find(|b| b.limit <= n);
    let _ = Iterator::find(&mut UP.iter(), |b| n > b.limit);
    let _ = rows.iter().find(|b| n < b.limit);
    let _ = SAME.iter().find(|b| n < b.limit && b.cost > 1);
    let _ = SAME.iter().find(|b| input.varying() < b.limit);
    let _ = SAME.iter().find(|b| b.limit < b.limit);
    let _ = SAME.iter().find(|b| b.limit == n);
    let _ = SAME.iter().find(|b| { consume(b); n < b.limit });
    let _ = SAME.iter().any(|b| n < b.limit);
}
fn consume(_: &Band) {}
struct Wide(u128);
impl Wide { const ALL_BANDS: [Self; 2] = [Self(0), Self(u128::MAX)]; }
fn wide(n: u128) {
    let _ = Wide::ALL_BANDS.iter().find(|b| n < b.0);
    let _ = Wide::ALL_BANDS.iter().find(|b| n > b.0);
}
struct Offset(isize);
const OFFSETS: [Offset; 2] = [Offset(isize::MIN), Offset(isize::MAX)];
fn offset(n: isize) {
    let _ = OFFSETS.iter().find(|b| n < b.0);
    let _ = OFFSETS.iter().find(|b| n > b.0);
}
struct Counter(i16);
impl Counter { const fn get(&mut self) -> i16 { self.0 += 1; self.0 } }
fn changing(counter: &mut Counter) {
    let _ = SAME.iter().find(|b| counter.get() < b.limit);
}
struct Custom;
impl Custom {
    fn find(self, _: impl Fn(&Band) -> bool) {}
    fn check(self, n: i16) { self.find(|b| n < b.limit); }
}
""",
    )
    verdict = compiler_verdict(tmp_path)
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "threshold-order"
    ) == (16, 17, 18, 19, 33, 39)
    assert any(
        row.line == 16 and "limit" in row.message and "SAME" in row.message
        for row in verdict.findings
    )
    check_review(
        tmp_path,
        rule="model-threshold-boundaries",
        lines=FrozenList((12, 13, 14, 15, 32, 38)),
    )


def test_winner_checks_compare_two_rows_of_the_same_collection(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""struct Row(u8);
fn beats(a: &Row, b: &Row) -> bool { a.0 > b.0 }
struct Rules;
impl Rules {
    fn beats(&self, a: &Row, b: &Row) -> bool { beats(a, b) }
    fn choose(&self, rows: &[Row], blocked: &[Row], fixed: &Row) {
        let fit: Vec<&Row> = rows.iter().filter(|r| r.0 > 1).collect();
        let _ = fit.iter().find(|a| !fit.iter().any(|b| self.beats(b, a)));
        let _ = rows.iter().find(|a| !rows.iter().any(|b| beats(a, b)));
        let _ = rows.iter().find(|a| !rows.iter().any(|b| b.0 > a.0));
        let _ = rows.iter().find(|a| !blocked.iter().any(|b| beats(b, a)));
        let _ = rows.iter().find(|a| !rows.iter().any(|b| beats(b, fixed)));
        let _ = rows.iter().find(|a| rows.iter().any(|b| beats(a, b)));
        let _ = rows.iter().find(|a| a.0 > 0);
        for row in rows { self.beats(row, fixed); }
    }
}
""",
    )
    check_review(
        tmp_path, rule="model-single-winner", lines=FrozenList((8, 9, 10))
    )


def test_run_extent_requires_a_shared_cursor_and_a_write(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""struct Run { cells: usize }
struct Plan<'a>(&'a [Run]);
impl Plan<'_> { fn runs(&self) -> &[Run] { self.0 } }
fn fill(out: &mut [u8], runs: &[Run], plan: Plan, other: Run) {
    let mut cells = out.iter_mut();
    for run in runs {
        for cell in cells.by_ref().take(run.cells) { *cell = 9; }
        for cell in cells.by_ref().take(other.cells) { *cell = 9; }
        for cell in cells.by_ref().take(run.cells) { observe(*cell); }
        for cell in cells.by_ref().take(2) { *cell = 9; }
    }
    for run in plan.runs() {
        for cell in cells.by_ref().take(run.cells) { *cell = 9; }
    }
    for run in runs {
        let mut fresh = out.iter_mut();
        for cell in fresh.by_ref().take(run.cells) { *cell = 9; }
    }
}
fn observe(_: u8) {}
fn array(out: &mut [u8], runs: [Run; 2]) {
    let mut cells = out.iter_mut();
    for run in &runs {
        for cell in cells.by_ref().take(run.cells) { *cell = 0; }
    }
}
""",
    )
    check_review(tmp_path, rule="model-run-extent", lines=FrozenList((7, 24)))
