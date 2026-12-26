from pathlib import Path

from std.collections import FrozenList

from tests.crates import crate
from tests.test_resolved_fixtures import compiler_verdict, sites
from tests.test_traversal import check_review


def test_iteration_distinguishes_failure_from_absence(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""type Row = Result<u8, u8>;
fn read(item: u8) -> Row { Ok(item) }
fn rows(values: Vec<Row>, bytes: Vec<u8>) {
    let _ = values.iter().flatten();
    let _ = Iterator::flatten(values.iter().copied());
    let _ = bytes.iter().copied().flat_map(read);
    let _ = Iterator::flat_map(bytes.iter(), |v| read(*v));
    let _ = values.iter().copied().filter_map(Row::ok);
    let _ = values.iter().filter_map(|r| r.ok());
    let _ = bytes.iter().filter_map(|v| read(*v).ok().map(u16::from));
    let _ = values.iter().copied().map_while(Result::ok);
    let _ = values.iter().find_map(|r| Result::ok(*r));
    let _ = (0..300).filter_map(|n| u8::try_from(n).ok());
    let _ = values.iter().flat_map(|row| row);
}
fn generic<I: Iterator<Item = Row>>(input: I) {
    let _ = input.flatten();
}
fn checked(input: Vec<u8>) -> Result<Vec<u8>, u8> {
    input.into_iter().map(read).collect()
}
fn selected(input: Vec<Option<Row>>) -> Result<Option<u8>, u8> {
    input.into_iter().find_map(std::convert::identity).transpose()
}
fn present(input: &mut [Option<u8>], rows: Vec<Vec<Row>>) {
    let _ = input.iter_mut().flatten();
    let _ = rows.iter().flatten();
    let _ = input.iter().flat_map(|v| *v);
    let _ = input.iter().filter_map(|v| *v);
    let _ = rows.into_iter().flatten().map(Result::ok);
    let _ = Some(Some(1)).flatten();
}
struct Custom;
impl Custom {
    fn ok(self) -> Option<u8> { None }
    fn flatten(self) {}
    fn flat_map(self, _f: fn(u8) -> Row) {}
}
fn unrelated(values: Vec<Custom>) {
    let _ = values.into_iter().filter_map(Custom::ok);
    Custom.flatten();
    Custom.flat_map(read);
}
fn also_lost(mut rows: Vec<Row>) {
    let _ = rows.iter_mut().flatten();
    let _ = rows.iter().copied().map(Result::ok).flatten();
    let _ = rows.iter().copied().flat_map(Result::ok);
    let success = |row: Row| row.ok();
    let _ = rows.into_iter().filter_map(success);
}
fn explicit_policy(rows: Vec<Row>) {
    let _ = rows.into_iter().filter_map(|row| match row {
        Ok(value) => Some(value),
        Err(0) => None,
        Err(value) => Some(value),
    });
}
""",
    )
    assert sites(compiler_verdict(tmp_path)) == (
        ("iterator-result-loss", 4),
        ("iterator-result-loss", 5),
        ("iterator-result-loss", 6),
        ("iterator-result-loss", 7),
        ("iterator-result-loss", 8),
        ("iterator-result-loss", 9),
        ("iterator-result-loss", 10),
        ("iterator-result-loss", 11),
        ("iterator-result-loss", 12),
        ("filter-map-conversion", 13),
        ("iterator-result-loss", 14),
        ("iterator-result-loss", 17),
        ("iterator-result-loss", 45),
        ("iterator-result-loss", 46),
        ("iterator-result-loss", 47),
        ("iterator-result-loss", 49),
    )


def test_iteration_names_the_state_transition(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""fn advance(state: &mut u8, step: u8) -> u8 {
    *state = step;
    *state
}
fn play(steps: Vec<u8>, external: &mut u8) {
    let mut state = 0;
    let _ = steps.iter().fold(0, |_, step| advance(&mut state, *step));
    let _ = steps.iter().copied().try_fold(0, |_, step| Some(step));
    let _ = Iterator::fold(steps.iter(), 0, |_, step| *step);
    let _ = steps.iter().map(|step| advance(&mut state, *step)).last();
    let _ = Iterator::last(Iterator::map(steps.iter(), |step| advance(external, *step)));
    let _ = steps.iter().filter_map(|step| Some(advance(&mut state, *step)));
    let _ = steps.iter().flat_map(|step| [advance(&mut state, *step)]);
    let _ = steps.iter().fold(0, |acc, step| acc + advance(&mut state, *step));
    let _ = steps.iter().try_fold(0, |acc, step| Some(acc + advance(&mut state, *step)));
}
fn explicit(steps: &mut [u8], offset: u8) {
    let _ = steps.iter().map(|step| step + offset).last();
    let _ = steps.iter().copied().fold(0, u8::saturating_add);
    let _ = steps.iter().try_fold(0_u8, |total, step| total.checked_add(*step));
    let _ = steps.iter().fold(0, |mut state, step| advance(&mut state, *step));
    let _ = steps.iter().scan(0, |state, step| Some(advance(state, *step)));
    let _ = steps.iter_mut().map(|step| advance(step, offset)).last();
    let mut state = 0;
    let _ = Some(1).map(|step| advance(&mut state, step));
    let _result = Ok::<_, u8>(1).map(|step| advance(&mut state, step));
    let _ = steps.iter().map(move |step| step + offset).last();
    let _ = steps.iter().map(|step| advance(&mut state, *step)).collect::<Vec<_>>();
    let consume = |step| advance(&mut state, step);
    let _ = steps.iter().copied().map(consume).last();
}
struct Custom;
impl Custom {
    fn fold(self, value: u8, _f: impl FnMut(u8, u8) -> u8) -> u8 { value }
}
fn unrelated() -> u8 { Custom.fold(1, |_, item| item) }
""",
    )
    assert sites(compiler_verdict(tmp_path)) == (
        ("fold-accumulator", 7),
        ("fold-accumulator", 8),
        ("fold-accumulator", 9),
        ("map-last-state", 10),
        ("map-last-state", 11),
        ("map-last-state", 30),
    )
    check_review(
        tmp_path,
        rule="model-iterator-state",
        lines=FrozenList((12, 13, 14, 15, 28)),
    )
