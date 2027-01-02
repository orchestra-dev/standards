from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.ast_grep import Match, Position
from checks.base.items import UNNAMED
from checks.base.values import Failed, Passed, Verdict, reason_of
from checks.plan.declaration import Finished, Invocation, Tools
from checks.runtime.adapters import completed
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import (
    CargoPackageId,
    WorkspaceFields,
    analysed,
    checked,
    checked_reports,
    confirmed_sources,
    inventory_written,
)
from standards_rust.rules.resolved import (
    Diagnostic,
    Report,
    SourceProof,
    proven_at_span,
    syntax_evidence,
)
from standards_testkit import shells
from standards_testkit.fakes import installed
from standards_testkit.helpers import ok
from standards_testkit.shells import faked, real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.effect import Effect, settled
from std.record import amend, to
from std.result import Err, Ok
from std.schema import Malformed

from tests.compiler import fixture_driver, host_capabilities
from tests.crates import MANIFEST, crate


def compiler_verdict(project: Path) -> Verdict:
    given = real(project, tools=SUBPROCESSES)
    driver = fixture_driver()
    return completed(checked(given, prebuilt=driver))


def test_resolved_result_and_discard_callbacks(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source=(
            "use std::mem::drop as discard;\n"
            "type Input = Result<u32, u32>;\n"
            "pub fn direct(input: Input) -> u32 { Input::unwrap_or_default(input) }\n"
            "pub fn intermediate(input: Input) -> u32 {\n"
            "    let value = Input::ok(input);\n"
            "    value.unwrap_or_default()\n"
            "}\n"
            "pub fn callback(input: Input) -> Result<(), u32> { input.map(discard) }\n"
            "pub fn local(drop: u32) -> u32 { std::convert::identity(drop) }\n"
            "pub fn release(value: String) { discard(value); }\n"
            "pub fn optional(value: Option<u32>) -> u32 { value.unwrap_or_default() }\n"
            "pub fn checked(input: Input) -> Input { Ok(input?) }\n"
        ),
    )
    verdict = compiler_verdict(tmp_path)
    assert FrozenList(
        (finding.rule, finding.line) for finding in verdict.findings
    ) == FrozenList((
        ("discarded-result-error", 3),
        ("discarded-result-error", 6),
        ("drop-fn", 8),
    ))


def test_core_host_operations_include_aliases_and_function_values(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source=(
            "use std::fs::read as load;\n"
            "pub fn direct(path: &str) -> std::io::Result<Vec<u8>> { load(path) }\n"
            "pub fn deferred() -> impl FnOnce(&'static str) -> std::io::Result<Vec<u8>> {\n"
            "    load::<&'static str>\n"
            "}\n"
            "pub fn ordinary(value: &str) -> usize { value.len() }\n"
            '#[cfg(test)] pub fn test_only() { let _ = std::fs::read("example"); }\n'
            "pub fn address() -> std::net::Ipv4Addr { std::net::Ipv4Addr::new(127, 0, 0, 1) }\n"
        ),
    )
    verdict = host_capabilities(
        real(tmp_path, tools=SUBPROCESSES), libraries=("example",)
    )
    assert [(finding.rule, finding.line) for finding in verdict.findings] == [
        ("core-host-capability", 2),
        ("core-host-capability", 4),
    ]


def test_workspace_dependency_change_rechecks_unchanged_macro_and_types(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source=(
            "use binding::{Saved, matches};\n"
            "pub struct Retained(pub Saved);\n"
            "pub fn selected(value: u8) -> bool { matches!(value, 3) }\n"
            "pub fn absolute(value: u8) -> bool { ::std::matches!(value, 3) }\n"
            "pub fn predicate(set: &std::collections::BTreeSet<u8>) -> bool {\n"
            "    let decision = set.contains(&3);\n"
            "    match (decision, set.contains(&2)) { (true, true) => true, _ => false }\n"
            "}\n"
        ),
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST + '\n[dependencies]\nbinding = { path = "provider" }\n'
    )
    provider = tmp_path / "provider"
    crate(
        provider, source="pub use std::matches; pub type Saved = Option<u32>;"
    )
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "binding")
    )

    assert compiler_verdict(tmp_path).status == Passed()
    assert compiler_verdict(tmp_path).status == Passed()

    _ = (provider / "src/lib.rs").write_text(
        """\
pub type Saved = Option<bool>;
#[macro_export] macro_rules! matches { ($($value:tt)*) => { false } }
"""
    )
    verdict = compiler_verdict(tmp_path)
    assert isinstance(verdict.status, Failed)
    assert sites(verdict) == (("bool-storage", 2), ("construct-macro", 3))
    assert compiler_verdict(tmp_path) == verdict


def sites(verdict: Verdict) -> OrderedSequence[tuple[str, int | None]]:
    return FrozenList(
        (finding.rule, finding.line) for finding in verdict.findings
    )


def default_lines(project: Path) -> OrderedSequence[int | None]:
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert reason_of(verdict.status) is None
    return FrozenList(
        line for rule, line in sites(verdict) if rule == "choose-default"
    )


def test_previous_field_requires_a_native_copy_of_the_destination(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
pub struct Pose { body: u8, aim: u8 }
pub struct Row { body: Option<u8> }
impl Row {
    pub fn apply(self, previous: Pose, aim: Option<u8>) -> Pose {
        Pose {
            body: self.body.unwrap_or(previous.body),
            aim: aim.unwrap_or(previous.aim),
        }
    }
}
pub struct Other { body: u8 }
pub struct Wrapped(Pose);
impl core::ops::Deref for Wrapped {
    type Target = Pose;
    fn deref(&self) -> &Pose { &self.0 }
}
pub struct Local;
impl Local { fn unwrap_or(self, _: u8) -> u8 { 0 } }
macro_rules! input { ($value:expr) => { $value } }
pub fn alternatives(input: Option<u8>, previous: Pose, other: Other, wrapper: Wrapped) {
    let held = input.unwrap_or(previous.body);
    let _ = Pose { body: input.unwrap_or(previous.aim), aim: held };
    let _ = Pose { body: input.unwrap_or(other.body), aim: held };
    let _ = Pose { body: input.unwrap_or(wrapper.body), aim: held };
    let _ = Pose { body: Local.unwrap_or(previous.body), aim: held };
    let _ = Pose { body: input.unwrap_or(input!(previous.body)), aim: held };
    let _ = Pose { body: input.unwrap_or(core::hint::black_box(previous).body), aim: held };
}
pub fn mutable(input: Option<u8>, mut previous: Pose) -> Pose {
    Pose { body: input.unwrap_or(previous.body), aim: 0 }
}
pub fn borrowed(input: Option<u8>, previous: &Pose) -> Pose {
    Pose { body: input.unwrap_or(previous.body), aim: 0 }
}
pub struct Text { body: String }
pub fn owned(input: Option<String>, previous: Text) -> Text {
    Text { body: input.unwrap_or(previous.body) }
}
pub struct Bytes { body: &'static [u8] }
pub struct Exact { body: &'static [u8; 1] }
pub fn coerced(input: Option<&'static [u8]>, previous: Exact) -> Bytes {
    Bytes { body: input.unwrap_or(previous.body) }
}
pub fn local(input: Option<u8>, pose: Pose) -> Pose {
    let _ = input.as_ref().unwrap_or(&pose.body);
    let before = pose;
    Pose { body: input.unwrap_or(before.body), aim: before.aim }
}
""",
    )
    rejected = (24, 25, 26, 27)
    assert default_lines(project) == rejected
    test = project / "tests/check.rs"
    test.parent.mkdir()
    _ = test.write_text(
        "#[test] fn check() { assert_eq!(core::mem::size_of::<example::Pose>(), 2); }"
    )
    assert default_lines(project) == rejected


@pytest.mark.parametrize(
    ("modules", "lines"),
    FrozenList((
        ("pub mod native;", ()),
        ("pub mod custom;", (3,)),
        ("pub mod native; pub mod custom;", (3,)),
        ("pub mod native; pub mod second;", (3,)),
        ("pub mod custom; pub mod native;", (3,)),
    )),
)
def test_previous_field_checks_every_inclusion_in_the_same_target(
    tmp_path: Path,
    modules: str,
    lines: OrderedSequence[int],
) -> None:
    project = repository(tmp_path)
    crate(project, source=modules)
    source = project / "src"
    _ = (source / "shared.rs").write_text(
        """\
pub struct Pose { aim: u8 }
pub fn apply(input: super::Input, previous: Pose) -> Pose {
    Pose { aim: input.unwrap_or(previous.aim) }
}
"""
    )
    include = '#[path = "shared.rs"] pub mod rows;\n'
    _ = (source / "native.rs").write_text(
        "pub type Input = Option<u8>;\n" + include
    )
    _ = (source / "second.rs").write_text(
        "pub type Input = Option<u8>;\n" + include
    )
    _ = (source / "custom.rs").write_text(
        """\
pub struct Input;
impl Input { fn unwrap_or(self, _: u8) -> u8 { 0 } }
"""
        + include
    )
    assert default_lines(project) == lines


def test_previous_field_keeps_only_computed_inner_fallbacks(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[derive(Clone, Copy)]
pub struct Aim(pub u8);
pub struct Pose { aim: Aim, other: Aim }
fn compute() -> Aim { Aim(11) }
pub fn apply(b: Option<Option<Aim>>, previous: Pose) -> Pose {
    Pose { aim: b.unwrap_or(Some(compute())).unwrap_or(previous.aim), other: previous.other }
}
pub fn sibling(b: Option<Option<Aim>>, previous: Pose) -> Pose {
    Pose { aim: b.unwrap_or(Some(compute())).unwrap_or(previous.other), other: previous.other }
}
pub fn multiline(b: Option<Option<Aim>>, previous: Pose) -> Pose {
    Pose { aim: b.unwrap_or(Some(compute()))
        .unwrap_or(previous.aim), other: previous.other }
}
""",
    )
    assert default_lines(project) == (6, 9, 12)


def test_previous_field_requires_agreement_across_owning_targets(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(not(test))] type Input = Option<u8>;
#[cfg(test)] struct Input;
#[cfg(test)] impl Input { fn unwrap_or(self, _: u8) -> u8 { 0 } }
struct Pose { aim: u8 }
fn apply(input: Input, previous: Pose) -> Pose {
    Pose { aim: input.unwrap_or(previous.aim) }
}
""",
    )
    assert default_lines(project) == (6,)


def test_previous_field_requires_stable_nested_declarations(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(not(test))] #[derive(Clone, Copy)] struct Aim(u8);
#[cfg(test)] #[derive(Clone, Copy)] struct Aim(u16);
#[cfg(not(test))] type Width = u8;
#[cfg(test)] type Width = u16;
#[derive(Clone, Copy)] struct Sight(Aim);
#[derive(Clone, Copy)] struct Size(Width);
#[derive(Clone, Copy)] struct Stable(u16);
#[derive(Clone, Copy)] enum Turn { Still, Moving(Stable) }
struct Pose { aim: Aim, sight: Sight, size: Size, turn: Turn }
struct Choice<T> { aim: T }
fn apply(previous: Pose, aim: Option<Aim>, sight: Option<Sight>, size: Option<Size>, turn: Option<Turn>) -> Pose {
    Pose {
        aim: aim.unwrap_or(previous.aim),
        sight: sight.unwrap_or(previous.sight),
        size: size.unwrap_or(previous.size),
        turn: turn.unwrap_or(previous.turn),
    }
}
fn change(previous: Choice<Aim>, aim: Option<Aim>) -> Choice<Aim> {
    Choice { aim: aim.unwrap_or(previous.aim) }
}
fn stable(previous: Choice<Stable>, aim: Option<Stable>) -> Choice<Stable> {
    Choice { aim: aim.unwrap_or(previous.aim) }
}
""",
    )
    assert default_lines(project) == (13, 14, 15, 20)


def test_previous_field_requires_one_field_definition_across_builds(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(not(test))] struct Pose { aim: u8 }
#[cfg(test)] struct Pose { aim: u8 }
fn apply(input: Option<u8>, previous: Pose) -> Pose {
    Pose { aim: input.unwrap_or(previous.aim) }
}
""",
    )
    assert default_lines(project) == (4,)


def test_previous_field_checks_type_arguments_even_on_unchanged_fields(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(not(test))] #[derive(Clone, Copy)] struct Aim(u8);
#[cfg(test)] #[derive(Clone, Copy)] struct Aim(u8);
#[derive(Clone, Copy)] struct Pair<T> { first: T, second: T }
struct Pose<T> { body: u8, aim: T }
fn apply(previous: Pose<Pair<Aim>>, input: Option<u8>) -> Pose<Pair<Aim>> {
    Pose { body: input.unwrap_or(previous.body), aim: previous.aim }
}
fn stable(previous: Pose<Pair<u8>>, input: Option<u8>) -> Pose<Pair<u8>> {
    Pose { body: input.unwrap_or(previous.body), aim: previous.aim }
}
""",
    )
    assert default_lines(project) == (6,)


def test_previous_field_keeps_adjustments_expansions_and_other_receivers(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
struct Record<T> { value: T }
macro_rules! pass { ($expr:expr) => { $expr } }
fn concrete(input: Option<u8>, previous: Record<u8>, result: Result<u8, ()>) {
    let café = Record { value: input.unwrap_or(previous.value) };
    let _ = Record { value: result.unwrap_or(previous.value) };
    let _ = Record { value: pass!(input.unwrap_or(previous.value)) };
    let _ = Record { value: pass!(input).unwrap_or(previous.value) };
    let _ = Record { value: (&input).unwrap_or(previous.value) };
    let _ = Record { value: input.unwrap_or(previous.value + 1) };
    let _ = Record { value: input.unwrap_or(input.unwrap_or(previous.value)) };
    let _ = Record { value: input.unwrap_or(previous.value).wrapping_add(1) };
    let _ = Record { value: input.unwrap_or(café.value) };
}
fn generic<T: Copy>(input: Option<T>, previous: Record<T>) -> Record<T> {
    Record { value: input.unwrap_or(previous.value) }
}
fn coerce(input: Option<&'static [u8]>, previous: Record<&'static [u8; 1]>) {
    let _ = Record { value: input.unwrap_or(previous.value) };
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert ("construct-macro", 6) in sites(verdict)
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "choose-default"
    ) == (7, 9, 10)
    reports = ok(
        analysed(real(project, tools=SUBPROCESSES)) > runtime.run(core_limit=1)
    )
    assert isinstance(reports, FrozenList)
    for report in reports:
        assert FrozenList(
            row.site.line for row in report.findings if row.proof
        ) == (4, 5, 8, 10, 11, 12, 15, 18)


def test_previous_field_retains_syntax_when_compilation_fails(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
struct Pose { aim: u8 }
fn read(previous: Pose) -> Pose {
    Pose { aim: missing().unwrap_or(previous.aim) }
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert isinstance(verdict.status, Failed)
    assert verdict.status.reason is not None
    assert "Cargo could not complete" in verdict.status.reason.text
    assert ("choose-default", 3) in sites(verdict)


def field_reports(project: Path, *, source: str) -> FrozenList[Report]:
    crate(project, source=source)
    given = real(project, tools=SUBPROCESSES)
    work = analysed(given, prebuilt=fixture_driver())
    reports = ok(work > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    return reports


PREVIOUS_AIM: Final = """\
struct Pose { aim: u8 }
fn apply(input: Option<u8>, previous: Pose) -> Pose {
    Pose { aim: input.unwrap_or(previous.aim) }
}
"""


def fallback_matches(name: PurePosixPath) -> FrozenList[Match]:
    return FrozenList((
        Match(
            path=name,
            line=3,
            column=16,
            end=Position(line=3, column=45),
            item=UNNAMED,
            rule="choose-default",
            message="fallback",
        ),
    ))


def field_proved(
    owners: OrderedSequence[Report],
    *,
    project: Path,
    syntax: OrderedSequence[Match],
) -> bool:
    name = PurePosixPath("src/lib.rs")
    texts = FrozenOrderedDict[PurePosixPath, str](((name, PREVIOUS_AIM),))
    inspection = confirmed_sources(project, reports=owners, texts=texts)
    hashes = ok(inspection > runtime.run(core_limit=1))
    evidence = syntax_evidence(
        syntax,
        reports=owners,
        project=PurePosixPath(project),
        hashes=hashes,
    )
    return any(row.rule == "previous-field" for row in evidence)


def test_previous_field_requires_unique_complete_spans(tmp_path: Path) -> None:
    project = repository(tmp_path)
    reports = field_reports(project, source=PREVIOUS_AIM)
    matches = fallback_matches(PurePosixPath("src/lib.rs"))
    accepted = partial(field_proved, project=project)
    first, _ = reports
    [outer] = matches
    inner = amend(outer, to(Match, end=Position(line=3, column=27)))
    missing = amend(outer, to(Match, end=None))
    assert not accepted(reports, syntax=FrozenList((missing,)))
    assert not accepted(reports, syntax=FrozenList((inner,)))
    assert accepted(reports, syntax=FrozenList((inner, outer)))
    assert not accepted(reports, syntax=FrozenList((outer, inner, outer)))
    proven = partial(
        proven_at_span, proof="previous-field", diagnostics=first.findings
    )
    assert proven(outer)
    assert not proven(inner)
    assert not proven(missing)
    assert not accepted(reports, syntax=FrozenList((*matches, *matches)))


def test_previous_field_keeps_missing_duplicate_and_stale_evidence(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    reports = field_reports(project, source=PREVIOUS_AIM)
    first, second = reports
    [vote] = FrozenList(
        row for row in first.findings if row.rule == "previous-field"
    )
    assert vote.proof is not None
    name = PurePosixPath("src/lib.rs")
    matches = fallback_matches(name)
    accepted = partial(field_proved, project=project, syntax=matches)

    assert accepted(reports)
    assert not accepted(
        FrozenList((first, amend(second, to(Report, files=FrozenList()))))
    )
    assert not accepted(
        FrozenList((
            first,
            amend(
                second,
                to(
                    Report,
                    findings=FrozenList((
                        amend(vote, to(Diagnostic, proof=None)),
                    )),
                ),
            ),
        ))
    )
    assert not accepted(FrozenList())
    assert not accepted(
        FrozenList((first, amend(second, to(Report, findings=FrozenList()))))
    )
    assert not accepted(
        FrozenList((
            first,
            amend(second, to(Report, findings=FrozenList((vote, vote)))),
        ))
    )
    conflict = amend(
        vote,
        to(
            Diagnostic,
            proof=amend(vote.proof, to(SourceProof, identity_sha256="0" * 64)),
        ),
    )
    assert not accepted(
        FrozenList((
            first,
            amend(second, to(Report, findings=FrozenList((conflict,)))),
        ))
    )
    assert not accepted(
        FrozenList((
            first,
            amend(second, to(Report, findings=FrozenList((vote, conflict)))),
        ))
    )
    _ = (project / name).write_text(
        PREVIOUS_AIM.replace("previous.aim", "other.aim")
    )
    assert not accepted(reports)


def test_only_targets_compiling_a_source_report_it_as_local(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source=(
            "pub mod shared;\n"
            "pub fn value() -> u8 { shared::answer() }\n"
            "pub fn repeat(seed: u8) -> [u8; 3] { [seed; 3] }\n"
        ),
    )
    library = tmp_path / "src/lib.rs"
    shared = tmp_path / "src/shared.rs"
    _ = shared.write_text("pub fn answer() -> u8 { 4 }\n")
    test = tmp_path / "tests/answer.rs"
    test.parent.mkdir()
    _ = test.write_text(
        """\
#[path = "../src/shared.rs"] mod shared;
#[test] fn answer() { assert_eq!(example::value(), shared::answer()); }
"""
    )
    given = real(tmp_path, tools=SUBPROCESSES)
    inspection = analysed(given, prebuilt=fixture_driver())
    reports = ok(inspection > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    sources = FrozenOrderedSet(row.target.source for row in reports)
    assert sources == FrozenOrderedSet((library, test))
    for row in reports:
        assert row.target.source in row.files
        assert shared in row.files
        assert (library in row.files) == (row.target.source == library)
        assert (test in row.files) == (row.target.source == test)


def test_feature_and_test_targets_provide_separate_evidence(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source=(
            '#[cfg(feature = "optional")]\n'
            "pub fn optional(value: Result<u8, u8>) -> u8 { value.unwrap_or_default() }\n"
            "#[test]\n"
            "fn test_target() { let _ = Result::<u8, u8>::Err(7).unwrap_or_default(); }\n"
        ),
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST + "\n[features]\noptional = []\n"
    )
    verdict = compiler_verdict(tmp_path)
    assert isinstance(verdict.status, Failed)
    assert sites(verdict) == (
        ("discarded-result-error", 2),
        ("discarded-result-error", 4),
    )


def test_numeric_choices_report_writes_with_the_resolved_field_name(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source=(
            "pub struct Observation { pub field: i64 }\n"
            "type Reading = Observation;\n"
            "macro_rules! recorded { ($value:expr) => { Reading { field: $value } }; }\n"
            "pub fn report(flag: bool, values: &[u8]) -> Observation {\n"
            "    let raw: u8 = flag.into();\n"
            "    let alias = i64::from(raw);\n"
            "    let mut reading = recorded!(alias);\n"
            "    reading.field = if flag { 0 } else { 1 };\n"
            "    reading.field = match flag { true => 1, false => 0 };\n"
            "    reading.field = values.iter().filter(|value| **value > 2).count() as i64;\n"
            "    let register = u16::from(flag) << 9;\n"
            "    reading.field += i64::from(register);\n"
            "    reading\n"
            "}\n"
        ),
    )
    verdict = compiler_verdict(tmp_path)
    assert sites(verdict) == (
        ("numeric-choice", 7),
        ("numeric-choice", 8),
        ("numeric-choice", 9),
    )
    assert all("`field`" in finding.message for finding in verdict.findings)


def test_trait_advice_uses_resolved_implementations(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source=(
            "use core::ops::Deref as Borrowed;\n"
            "pub struct Wrapper(u8);\n"
            "impl Borrowed for Wrapper {\n"
            "    type Target = u8;\n"
            "    fn deref(&self) -> &u8 { &self.0 }\n"
            "}\n"
            "impl Wrapper { pub fn named(value: u8) -> Self { Self(value) } }\n"
            "impl From<u8> for Wrapper { fn from(value: u8) -> Self { Self::named(value) } }\n"
            "impl From<u16> for Wrapper { fn from(value: u16) -> Self { Self::named(value as u8) } }\n"
            "pub mod other { pub trait Deref { fn get(&self, key: u8) -> u8; } }\n"
            "impl other::Deref for Wrapper { fn get(&self, key: u8) -> u8 { key } }\n"
            "pub trait Readings { fn first(&self) -> u8; fn second(&self) -> u8; }\n"
            "pub trait Counter { fn take(&mut self) -> u8; }\n"
            "pub fn first(readings: &dyn Readings) -> u8 { readings.first() }\n"
        ),
    )
    verdict = compiler_verdict(tmp_path)
    assert sites(verdict) == (
        ("impl-trait", 11),
        ("construct-item-trait", 12),
        ("dyn", 14),
    )


def test_rules_admits_the_resolved_macro_and_rejects_only_the_drop_function(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source=(
            "pub fn equal(value: u8) -> bool { ::std::matches!(value, 4) }\n"
            "pub fn identity(drop: u8) -> u8 { std::convert::identity(drop) }\n"
            "pub fn ignored(values: Option<u8>) -> Option<()> { values.map(::std::mem::drop) }\n"
        ),
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    relevant = FrozenList(
        (rule, line)
        for rule, line in sites(verdict)
        if rule in {"drop-fn", "construct-macro"}
    )
    assert relevant == (("drop-fn", 3),)


def test_syntax_findings_keep_the_reason_compiler_analysis_failed(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="pub fn predicate(value: u32) -> bool { value > missing() }\n",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert ("predicate-name", 1) in sites(verdict)
    assert isinstance(verdict.status, Failed)
    assert verdict.status.reason is not None
    assert (
        "Cargo could not complete resolved analysis"
        in verdict.status.reason.text
    )


def test_missing_compiler_coverage_is_not_a_pass(tmp_path: Path) -> None:
    crate(tmp_path, source="pub fn count() -> u8 { 5 }")

    def opaque_cargo(request: Invocation) -> Effect[Finished]:
        if "check" in request.argv:
            return settled(
                Ok(
                    Finished(
                        status=0,
                        stdout=b'{"reason":"build-finished","success":true}\n',
                    )
                )
            )
        return SUBPROCESSES.run(request)

    given = real(tmp_path, tools=Tools(run=opaque_cargo, locate=installed))
    verdict = completed(checked(given))
    assert isinstance(verdict.status, Failed)
    assert verdict.status.reason is not None
    assert verdict.status.reason.text.startswith(
        "Cargo target coverage differs"
    )


def test_core_accepts_a_serde_model(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="#[derive(serde::Serialize)] pub struct Row { pub id: u64 }",
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    )
    assert (
        host_capabilities(
            real(tmp_path, tools=SUBPROCESSES), libraries=("example",)
        ).status
        == Passed()
    )


def test_a_numeric_constructor_reaches_the_record_field(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source="""\
pub struct Reading { pub label: String, pub bytes: Vec<u8> }
impl Reading {
    fn quantity(label: &str, value: i64) -> Self {
        Self { label: label.to_owned(), bytes: value.to_le_bytes().to_vec() }
    }
}
pub fn stored(flag: bool) -> Reading {
    let aliased = i64::from(flag);
    Reading::quantity("arrival", aliased)
}
pub fn count(events: &[u8]) -> Reading {
    Reading::quantity("events", events.len() as i64)
}
pub struct Unrelated;
impl Unrelated {
    fn quantity(_: &str, _: i64) -> Self { Self }
}
pub fn discarded(flag: bool) -> Unrelated {
    Unrelated::quantity("arrival", i64::from(flag))
}
""",
    )
    verdict = compiler_verdict(tmp_path)
    assert sites(verdict) == (("numeric-choice", 9),)
    assert any("`bytes`" in finding.message for finding in verdict.findings)


def test_only_a_proven_vector_write_forwards_the_numeric_field(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""\
pub struct Reading { pub field: String, pub value: i64 }
fn observation(out: &mut Vec<Reading>, field: String, value: impl Into<i64>) {
    out.push(Reading { field, value: value.into() });
}
fn recorded(out: &mut Vec<Reading>, value: i64) {
    Vec::push(out, Reading { field: String::new(), value })
}
pub struct Sink;
impl Sink { fn push(&mut self, _: Reading) {} }
fn ignored(out: &mut Sink, value: i64) {
    out.push(Reading { field: String::new(), value });
}
pub fn project(out: &mut Vec<Reading>, enabled: bool, events: &[u8]) {
    observation(out, String::from("mix.echo_enabled"), u8::from(enabled));
    let aliased = if enabled { 0 } else { 1 };
    recorded(out, aliased);
    observation(out, String::from("events"), events.len() as i64);
    observation(out, String::from("mask"), u8::from(enabled) << 2);
    ignored(&mut Sink, i64::from(enabled));
}
""",
    )
    verdict = compiler_verdict(tmp_path)
    assert sites(verdict) == (("numeric-choice", 14), ("numeric-choice", 16))
    audio, stored = verdict.findings
    assert "`mix.echo_enabled`" in audio.message
    assert "`value`" in audio.message
    assert "`value`" in stored.message


def test_an_external_operation_names_the_destination_at_the_write(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    provider = tmp_path / "measurements"
    crate(
        provider,
        source="""\
pub struct Reading { pub field: i64 }
impl Reading {
    pub fn quantity(field: i64) -> Self { Self { field } }
}
pub struct Observation { pub field: String, pub bytes: Vec<u8> }
impl Observation {
    pub fn quantity(field: impl Into<String>, value: i64) -> Self {
        Self { field: field.into(), bytes: value.to_le_bytes().to_vec() }
    }
}
pub struct Unrelated;
impl Unrelated {
    pub fn quantity(_value: i64) -> Self { Self }
}
""",
    )
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "measurements")
    )
    crate(
        project,
        source="""\
pub use readings::{Reading as Saved, Observation, Unrelated};
macro_rules! observed { ($value:expr) => { Saved::quantity($value) } }
pub fn direct(flag: bool) -> Saved {
    readings::Reading::quantity(i64::from(flag))
}
pub fn generated(flag: bool) -> Saved {
    let number = if flag { 0 } else { 1 };
    observed!(number)
}
pub fn arrival(up: bool) -> Observation {
    Observation::quantity("arrival.status-bar-up", i64::from(up))
}
pub fn count(items: &[u8]) -> Saved { Saved::quantity(items.len() as i64) }
pub fn ignored(flag: bool) -> Unrelated { Unrelated::quantity(i64::from(flag)) }
""",
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nreadings = { path = "../measurements", package = "measurements" }\n'
    )
    verdict = compiler_verdict(project)
    assert sites(verdict) == (
        ("numeric-choice", 4),
        ("numeric-choice", 8),
        ("numeric-choice", 11),
    )
    direct, _, observed = verdict.findings
    assert "`field`" in direct.message
    assert "`arrival.status-bar-up`" in observed.message
    assert "`bytes`" in observed.message
    assert not (project / "Cargo.lock").exists()


def test_rules_find_serde_even_through_bindings_and_expansion(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
use serde::{Serialize, Deserialize, Serializer, Deserializer};
macro_rules! wire { ($writer:ident, $value:expr) => { $writer.serialize_bool($value) } }
pub fn direct<S: Serializer>(output: S, active: bool) -> Result<S::Ok, S::Error> {
    output.serialize_bool(active)
}
pub fn indirect<S: Serializer>(output: S, active: bool) -> Result<S::Ok, S::Error> {
    let writer = output;
    writer.serialize_bool(active)
}
pub fn generated<S: Serializer>(output: S, active: bool) -> Result<S::Ok, S::Error> {
    wire!(output, active)
}
pub fn value<S: Serializer>(output: S, active: bool) -> Result<S::Ok, S::Error> {
    active.serialize(output)
}
pub fn read<'de, D: Deserializer<'de>>(input: D) -> Result<bool, D::Error> {
    let reader = input;
    bool::deserialize(reader)
}
#[derive(Serialize, Deserialize)]
pub enum State { Ready, Waiting }
pub struct Local;
impl Local { pub fn serialize_bool(self, _flag: bool) -> u32 { 0 } }
pub fn ignored(active: bool) -> u32 { Local.serialize_bool(active) }
pub fn predicate<S: Serializer>(output: S, active: bool) -> Result<S::Ok, S::Error> {
    if active { output.serialize_str("ready") } else { output.serialize_str("waiting") }
}
""",
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    )
    given = real(project, tools=SUBPROCESSES)
    verdict = shells.checked("rust", check="rules", given=given)
    assert sorted(
        line
        for rule, line in sites(verdict)
        if rule == "serde-bool-codec" and line is not None
    ) == [4, 8, 11, 14, 18]
    drift = shells.checked("rust", check="exceptions", given=given)
    assert all(rule != "serde-bool-codec" for rule, _ in sites(drift))


def test_compiler_work_starts_at_the_runner(tmp_path: Path) -> None:
    crate(tmp_path, source="pub fn count() -> u8 { 5 }")
    marker = tmp_path / "invoked"

    def unavailable(request: Invocation) -> Finished:
        _ = marker.write_text(" ".join(request.argv))
        return Finished(status=1)

    given = real(tmp_path, tools=faked(unavailable))
    work = checked(given)
    assert not marker.exists()
    result = completed(work)
    assert isinstance(result.status, Failed)
    assert "rustc -vV" in marker.read_text()


def test_inventory_sorts_before_decoding_and_keeps_the_last_complete_file(
    tmp_path: Path,
) -> None:
    evidence = tmp_path / "build/evidence"
    evidence.mkdir(parents=True)
    first = EVIDENCE.replace("sample", "first")
    second = EVIDENCE.replace("sample", "second")
    _ = (evidence / "a.json").write_text(second)
    _ = (evidence / "b.json").write_text(first)
    given = shells.context(tmp_path, logs=tmp_path)
    inventory = tmp_path / "inventory.json"
    assert (
        inventory_written(given, scratch=tmp_path) > runtime.run(core_limit=1)
    ) == Ok(None)
    before = inventory.read_text()
    assert before == f"[{first},{second}]"
    _ = (evidence / "c.json").write_text("{")
    result = inventory_written(given, scratch=tmp_path) > runtime.run(
        core_limit=1
    )
    assert isinstance(result, Err)
    assert isinstance(result.error, Malformed)
    assert inventory.read_text() == before


ARTIFACT: Final = b'{"reason":"compiler-artifact","package_id":"sample","target":{"src_path":"src/lib.rs"},"manifest_path":"Cargo.toml","profile":{"test":false},"fresh":false,"features":["specific"]}'
EVIDENCE: Final = '{"schema":2,"source":"src/lib.rs","manifest":"Cargo.toml","package":"sample","artifact":"library","profile":"build","target":"x86_64-unknown-linux-gnu","features":["specific"],"files":[],"findings":[],"allowed_macros":[]}'
SELECTED: Final = FrozenOrderedSet[str](("numeric-choice",))


@pytest.mark.parametrize(
    "evidence",
    FrozenList((
        (),
        (EVIDENCE, EVIDENCE),
        (EVIDENCE.replace("specific", "other"),),
        (EVIDENCE.replace("build", "test"),),
        (EVIDENCE.replace("src/lib.rs", "src/main.rs"),),
    )),
)
def test_partial_or_duplicate_coverage_cannot_pass_a_selected_rule(
    tmp_path: Path,
    evidence: OrderedSequence[str],
) -> None:
    folder = tmp_path / "evidence"
    folder.mkdir()
    for index, text in enumerate(evidence):
        _ = (folder / f"{index}.json").write_text(text)
    check = checked_reports(
        shells.context(tmp_path),
        directory=tmp_path,
        finished=Finished(status=0, stdout=ARTIFACT),
        workspace=workspace(tmp_path),
        selected=SELECTED,
    )
    verdict = ok(check > runtime.run)
    assert isinstance(verdict, Verdict)
    assert isinstance(verdict.status, Failed)
    assert verdict.status.reason is not None
    assert "target coverage" in verdict.status.reason.text


def workspace(root: Path) -> WorkspaceFields:
    return WorkspaceFields(
        packages=FrozenList(),
        workspace_root=root,
        workspace_members=FrozenList((CargoPackageId("sample"),)),
    )


def test_malformed_unselected_diagnostic_still_refuses_the_report(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "evidence"
    folder.mkdir()
    broken = EVIDENCE.replace(
        '"findings":[]', '"findings":[{"rule":"drop-fn"}]'
    )
    _ = (folder / "answer.json").write_text(broken)
    check = checked_reports(
        shells.context(tmp_path),
        directory=tmp_path,
        finished=Finished(status=0, stdout=ARTIFACT),
        workspace=workspace(tmp_path),
        selected=SELECTED,
    )
    assert isinstance(check > runtime.run, Err)
