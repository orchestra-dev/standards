from pathlib import Path
from typing import Final

import pytest
from checks.base.values import Failed, Passed, Verdict
from checks.plan.declaration import Finished, Invocation, Tools
from checks.runtime.adapters import completed
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.fakes import installed
from standards_testkit.helpers import ok
from standards_testkit.shells import faked, real
from standards_testkit.worktrees import repository
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.effect import Effect, settled
from std.result import Err, Ok
from std.schema import Malformed

from standards_rust.languages.resolved import (
    CargoPackageId,
    WorkspaceFields,
    checked,
    checked_reports,
    inventory_written,
)
from tests.compiler import host_capabilities
from tests.crates import MANIFEST, crate


def compiler_verdict(project: Path) -> Verdict:
    given = real(project, tools=SUBPROCESSES)
    return completed(checked(given))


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

    given = real(tmp_path, tools=SUBPROCESSES)
    assert completed(checked(given)).status == Passed()
    assert completed(checked(given)).status == Passed()

    _ = (provider / "src/lib.rs").write_text(
        """\
pub type Saved = Option<bool>;
#[macro_export] macro_rules! matches { ($($value:tt)*) => { false } }
"""
    )
    verdict = completed(checked(given))
    assert isinstance(verdict.status, Failed)
    assert sites(verdict) == (("bool-storage", 2), ("construct-macro", 3))
    assert completed(checked(given)) == verdict


def sites(verdict: Verdict) -> OrderedSequence[tuple[str, int | None]]:
    return FrozenList(
        (finding.rule, finding.line) for finding in verdict.findings
    )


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
        ("impl-trait", 3),
        ("impl-trait", 8),
        ("construct-item-trait", 12),
        ("dyn", 14),
    )
    assert any(
        "Wrapper::named" in finding.message for finding in verdict.findings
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
    _ = (evidence / "a.json").write_text('{"id":2}')
    _ = (evidence / "b.json").write_text('{"id":1}')
    given = shells.context(tmp_path, logs=tmp_path)
    inventory = tmp_path / "inventory.json"
    assert (
        inventory_written(given, scratch=tmp_path) > runtime.run(core_limit=1)
    ) == Ok(None)
    before = inventory.read_text()
    assert before == '[{"id":1},{"id":2}]'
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


def test_only_standard_predicates_in_tests_are_admitted(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
pub fn live(ready: bool) { assert!(ready); }
#[cfg(test)] mod examples {
    fn helper(ready: bool) { assert!(ready); }
    #[test] fn predicates() {
        let values = vec![1, 2];
        ::std::assert!(!values.is_empty());
        core::assert!(values.len() > 1, "missing values");
        assert!(values.len() == 2);
        assert!((values.len() != 1));
        assert!(values.len() == 2 && !values.is_empty());
        assert_eq!(values.len(), 2);
        assert_ne!(values.len(), 1);
        macro_rules! assert { ($v:expr) => { () } }
        assert!(false);
    }
}
#[test] fn direct() { assert!(true); }
#[test] fn renamed() {
    use core::assert as ensure;
    ensure!(Some(1).is_some());
    ensure!(((1 == 2)), "different");
    ensure!(std::mem::size_of::<(u8, u16)>() > 0);
    panic!("still forbidden");
}
#[cfg(any(test, debug_assertions))]
fn shared(ready: bool) { assert!(ready); }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenOrderedSet(
        line for rule, line in sites(verdict) if rule == "construct-macro"
    ) == FrozenOrderedSet((1, 5, 8, 9, 14, 21, 23, 26))


def test_integration_helpers_require_the_standard_assertion(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(project, source="pub fn ready() -> bool { true }\n")
    tests = project / "tests"
    tests.mkdir()
    _ = (tests / "sample.rs").write_text(
        """\
fn helper() {
    std::assert!(example::ready());
    assert!(example::ready() == true);
    assert!(example::ready() && 2 != 3);
    assert!((1, 2) != (1, 3));
}
mod foreign {
    macro_rules! assert { ($v:expr) => { () } }
    pub(super) use assert as ensure;
}
#[test] fn exercised() {
    helper();
    foreign::ensure!(false);
    assert!(example::ready(), "predicate with {}", 1);
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "construct-macro"
    ) == FrozenList((3, 5, 13))


def test_diagnostic_labels_require_private_test_use_and_fixed_inputs(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
struct Runtime { name: &'static str }
fn production() -> String { format!("{}", Runtime { name: "value" }.name) }
#[cfg(test)] mod cases {
    struct Difference { label: &'static str, value: usize }
    impl Difference {
        fn new(label: &'static str, value: usize) -> Self {
            Self { label, value }
        }
    }
    fn field(label: &'static str) -> Difference { Difference::new(label, 1) }
    struct Exposed { pub label: &'static str }
    pub struct Public { label: &'static str }
    struct Key { label: &'static str }
    struct Variable { label: &'static str }
    struct Unused { label: &'static str }
    struct Destructured { label: &'static str }
    struct Mutable { label: &'static str }
    #[test] fn diagnostics() {
        let delta = field("row");
        let _ = format!("{} differed by {}", delta.label, delta.value);
        let _ = format!("{}", Exposed { label: "public" }.label);
        let _ = format!("{}", Public { label: "public" }.label);
        let key = Key { label: "key" };
        let _ = format!("{}", key.label);
        assert_eq!(key.label, "key");
        let leaked = Box::leak(String::from("input").into_boxed_str());
        let _ = format!("{}", Variable { label: leaked }.label);
        let _ = Unused { label: "unused" };
        let row = Destructured { label: "row" };
        let _ = format!("{}", row.label);
        let Destructured { label } = row;
        let mut item = Mutable { label: "one" };
        item.label = "two";
        let _ = format!("{}", item.label);
    }
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenOrderedSet(
        line for rule, line in sites(verdict) if rule == "static-str"
    ) == FrozenOrderedSet((1, 11, 12, 13, 14, 15, 16, 17))


def test_literal_rows_and_mixed_method_calls_are_checked(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(test)] mod cases {
    struct Row { name: &'static str, number: u8 }
    impl Row {
        fn new(name: &'static str, number: u8) -> Self { Self { name, number } }
    }
    struct Mixed { name: &'static str }
    struct Maker;
    impl Maker {
        fn build(&self, name: &'static str) -> Mixed { Mixed { name } }
    }
    struct Key { name: &'static str }
    #[test] fn diagnostics() {
        let _ = [("left", 1), ("right", 2)].into_iter()
            .map(|(name, number)| Row::new(name, number))
            .map(|row| format!("{} {}", row.name, row.number))
            .collect::<Vec<_>>();
        let maker = Maker;
        let fixed = Maker::build(&maker, "first");
        let leaked = Box::leak(String::from("input").into_boxed_str());
        let dynamic = maker.build(leaked);
        let _ = format!("{} {}", fixed.name, dynamic.name);
        let _ = [("left", 1), (&*leaked, 2)].into_iter()
            .map(|(name, _)| Key { name })
            .map(|key| format!("{}", key.name))
            .collect::<Vec<_>>();
    }
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "static-str"
    ) == FrozenList((6, 9, 11))


def test_test_build_cannot_admit_a_different_runtime_macro(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(project, source="mod fixture_tests;\n")
    _ = (project / "src/fixture_tests.rs").write_text(
        """\
#[cfg(test)] use core::assert as ensure;
#[cfg(not(test))] macro_rules! ensure { ($v:expr) => { () } }
pub fn shared() { ensure!(true); }
#[test] fn isolated() { ensure!(true); }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "construct-macro"
    ) == FrozenList((3,))


def test_label_constructor_used_by_runtime_keeps_both_findings(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(project, source="mod fixture_tests;\n")
    _ = (project / "src/fixture_tests.rs").write_text(
        """\
struct Detail { name: &'static str }
fn detail(name: &'static str) -> Detail { Detail { name } }
#[cfg(not(test))]
pub fn production() -> String { format!("{}", detail("live").name) }
#[test] fn isolated() { let _ = format!("{}", detail("sample").name); }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "static-str"
    ) == FrozenList((1, 2))


def test_allowed_resolution_does_not_hide_a_forbidden_macro(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(test)] use core::matches as ensure;
#[cfg(not(test))] use core::assert as ensure;
#[cfg(test)] fn input() -> &'static str { "expected" }
#[cfg(not(test))] fn input() -> bool { true }
pub fn shared() { let _ = ensure!(input(), "expected"); }
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "construct-macro"
    ) == FrozenList((5,))


def test_label_literal_must_be_written_at_its_source(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
#[cfg(test)] mod cases {
    struct Authored { name: &'static str }
    struct Expanded { name: &'static str }
    struct InRows { name: &'static str }
    #[test] fn show() {
        let _ = format!("{}", Authored { name: r"fixed" }.name);
        let _ = format!("{}", Expanded { name: env!("CARGO_PKG_NAME") }.name);
        let _ = [("one", 1), (include_str!("lib.rs"), 2)].into_iter()
            .map(|(name, _)| InRows { name })
            .map(|row| format!("{}", row.name))
            .collect::<Vec<_>>();
    }
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        line for rule, line in sites(verdict) if rule == "static-str"
    ) == FrozenList((3, 4))


def test_only_standard_vector_repetition_is_admitted(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
use std::vec as repeated;
use std::vec as info;
pub fn ordinary() -> Vec<u8> { vec![0; 3] }
pub fn qualified() -> Vec<u8> { ::std::vec!({ let value = 7; value }; 2) }
pub fn renamed() -> Vec<&'static str> { repeated![";"; 1] }
pub fn list() -> Vec<u8> { repeated![{ let value = 7; value }] }
pub fn empty() -> Vec<u8> { repeated![] }
pub fn misleading_list() -> Vec<u8> { info![1] }
pub fn misleading_empty() -> Vec<u8> { info![] }
mod shadow {
    macro_rules! vec { ($value:expr; $count:expr) => { ::std::vec![$value; $count] } }
    use vec;
    use self::vec as info;
    pub fn bare() -> Vec<u8> { vec![0; 1] }
    pub fn misleading() -> Vec<u8> { info![0; 1] }
    pub fn qualified() -> Vec<u8> { self::vec![0; 1] }
}
#[cfg(test)] use std::vec as trace;
#[cfg(not(test))] macro_rules! trace { ($value:expr; $count:expr) => { Vec::new() } }
pub fn disputed() -> Vec<u8> { trace![0; 1] }
macro_rules! forward { ($value:expr) => { $value } }
pub fn forwarded() -> Vec<u8> { forward!(vec![0; 1]) }
#[test]
fn ordinary_test() {
    let values = vec![0; 3];
    assert_eq!(values, vec![0; 3]);
    assert_ne!(values, vec![1; 3]);
    let _: Vec<u8> = forward!(vec![0; 3]);
}
""",
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        sorted(
            line
            for rule, line in sites(verdict)
            if rule == "construct-macro" and line is not None
        )
    ) == FrozenList((6, 7, 8, 9, 14, 15, 16, 20, 22, 22, 28, 28))


def test_vector_replacement_cannot_reuse_the_source_spans(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source="""\
use replacement::rewrite;
#[rewrite]
pub fn disguised() -> Vec<u8> { info![0; 3] }
pub fn direct() -> Vec<u8> { vec![0; 3] }
""",
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST + '\n[dependencies]\nreplacement = { path = "replacement" }\n'
    )
    provider = project / "replacement"
    crate(
        provider,
        source="""\
extern crate proc_macro;
use proc_macro::{Group, Ident, TokenStream, TokenTree};

#[proc_macro_attribute]
pub fn rewrite(_: TokenStream, body: TokenStream) -> TokenStream {
    replace(body)
}

fn replace(tokens: TokenStream) -> TokenStream {
    tokens.into_iter().map(|token| match token {
        TokenTree::Ident(name) if name.to_string() == "info" => {
            TokenTree::Ident(Ident::new("vec", name.span()))
        }
        TokenTree::Group(group) => {
            let mut rebuilt = Group::new(group.delimiter(), replace(group.stream()));
            rebuilt.set_span(group.span());
            TokenTree::Group(rebuilt)
        }
        token => token,
    }).collect()
}
""",
    )
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "replacement")
        + "\n[lib]\nproc-macro = true\n"
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert FrozenList(
        (finding.path, finding.line)
        for finding in verdict.findings
        if finding.rule == "construct-macro"
    ) == FrozenList(((Path("src/lib.rs"), 3),))
