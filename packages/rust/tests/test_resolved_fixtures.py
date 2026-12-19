from pathlib import Path
from typing import Final

from checks.base.values import Failed, Passed, Verdict
from checks.plan.declaration import Finished, Invocation
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.shells import faked, real
from standards_testkit.worktrees import repository
from std.collections import FrozenList, OrderedSequence

from standards_rust.languages.resolved import checked
from standards_rust.languages.resolved_inputs import digest
from tests.judges import host_capabilities

MANIFEST: Final = (
    '[package]\nname = "example"\nversion = "0.1.0"\nedition = "2024"\n'
)


def crate(path: Path, *, source: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _ = (path / "Cargo.toml").write_text(MANIFEST)
    folder = path / "src"
    folder.mkdir(exist_ok=True)
    _ = (folder / "lib.rs").write_text(source)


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
    verdict = checked(real(tmp_path, tools=SUBPROCESSES))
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
    assert checked(given).status == Passed()
    assert checked(given).status == Passed()

    _ = (provider / "src/lib.rs").write_text(
        """\
pub type Saved = Option<bool>;
#[macro_export] macro_rules! matches { ($($value:tt)*) => { false } }
"""
    )
    verdict = checked(given)
    assert isinstance(verdict.status, Failed)
    assert sites(verdict) == (("bool-storage", 2), ("construct-macro", 3))
    assert checked(given) == verdict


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
    verdict = checked(real(tmp_path, tools=SUBPROCESSES))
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
    verdict = checked(real(tmp_path, tools=SUBPROCESSES))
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
    verdict = checked(real(tmp_path, tools=SUBPROCESSES))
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


def test_the_evidence_key_changes_if_a_path_dependency_changes(
    tmp_path: Path,
) -> None:
    project = repository(tmp_path)
    provider = tmp_path / "provider"
    crate(project, source="pub fn pass() -> u8 { dependency::value() }")
    _ = (project / "Cargo.toml").write_text(
        MANIFEST + '\n[dependencies]\ndependency = { path = "../provider" }\n'
    )
    crate(provider, source="pub fn value() -> u8 { 1 }")
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "dependency")
    )
    given = real(project, tools=SUBPROCESSES)
    derived = digest(given)
    assert derived is not None
    assert digest(given) == derived
    _ = (provider / "src/lib.rs").write_text("pub fn value() -> u8 { 2 }")
    assert digest(given) != derived


def test_missing_compiler_coverage_is_not_a_pass(tmp_path: Path) -> None:
    crate(tmp_path, source="pub fn count() -> u8 { 5 }")

    def opaque_cargo(request: Invocation) -> Finished:
        if "check" in request.argv:
            return Finished(
                status=0, stdout=b'{"reason":"build-finished","success":true}\n'
            )
        return SUBPROCESSES.run(request)

    given = real(tmp_path, tools=faked(opaque_cargo))
    verdict = checked(given)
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
    verdict = checked(real(tmp_path, tools=SUBPROCESSES))
    assert sites(verdict) == (("numeric-choice", 9),)
    assert any("`bytes`" in finding.message for finding in verdict.findings)
