from hashlib import sha256
from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.ast_grep import Match, Position
from checks.base.items import UNNAMED
from checks.base.values import reason_of
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import analysed
from standards_rust.rules.resolved import Diagnostic, Report, syntax_evidence
from standards_testkit.helpers import ok
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, to

from tests.crates import MANIFEST

DEFAULT_RULES: Final = FrozenList(("guard-fallback", "assign-field"))
REPORT: Final = """\
enum Report { Arrive(u8), Leave(u8), Station(u8), Read }
use Report::*;
"""


def findings(
    root: Path,
    files: OrderedMapping[str, str],
    *,
    rules: OrderedSequence[str] = DEFAULT_RULES,
) -> OrderedSequence[str]:
    project = tracked_project(root / "project", files=files)
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert reason_of(result.status) is None
    return FrozenList(
        f"{row.path}:{row.line}: {row.rule}"
        for row in result.findings
        if row.rule in rules
    )


def test_the_next_fallback_can_name_the_guarded_variants(
    tmp_path: Path,
) -> None:
    source = (
        REPORT
        + """\
struct Map { status: [u8; 2] }
impl Map {
    fn record(&mut self, report: Report) {
        match report {
            Station(n) => self.status[0] = n,
            Arrive(n) if self.status[0] < n => {
                self.status[0] = n;
            }
            Read => {}
            Leave(n) if self.status[0] == n => self.status[0] = 0,
            Leave(_) | Arrive(_) => {}
        }
    }
}
fn nested(input: (Option<String>, Option<u8>)) {
    match input {
        (Some(text), _) if text.is_empty() => {}
        (Some(_), _) | (None, Some(_)) => {}
        (None, None) => {}
    }
}
fn separate(report: Report) -> u8 {
    match report {
        Arrive(a) if a > 0 => a,
        Leave(b) if b > 0 => b,
        Arrive(_) => 0,
        Leave(_) => 1,
        Station(n) => n,
        Read => 2,
    }
}
"""
    )
    assert (
        findings(
            tmp_path,
            FrozenOrderedDict.of({
                "Cargo.toml": MANIFEST,
                "src/lib.rs": source,
            }),
        )
        == ()
    )


def test_a_redirect_or_an_extra_variant_keeps_the_guard(tmp_path: Path) -> None:
    source = (
        REPORT
        + """\
fn partial(report: Report) -> u8 {
    match report {
        Arrive(a) if a > 6 => a,
        Leave(b) if b > 0 => b,
        Arrive(5) => 5,
        Arrive(_) | Leave(_) => 0,
        Station(n) => n,
        Read => 1,
    }
}
fn repeated(report: Report) -> u8 {
    match report {
        Arrive(a) if a > 6 => a,
        Arrive(b) if b > 0 => b,
        Arrive(_) => 0,
        Leave(_) | Station(_) | Read => 1,
    }
}
fn extra(report: Report) -> u8 {
    match report {
        Arrive(a) if a > 6 => a,
        Leave(b) if b > 0 => b,
        Arrive(_) | Station(_) | Leave(_) => 0,
        Read => 1,
    }
}
fn absent(number: Option<u8>) -> u8 {
    match number {
        Some(n) if n > 0 => n,
        Some(_) | None => 0,
    }
}
fn nested(report: Report) -> u8 {
    match report {
        Arrive(n) if n > 0 => n,
        Arrive(0) => 0,
        Arrive(_) => match Read { Arrive(_) => 1, _ => 3 },
        Leave(_) | Station(_) | Read => 2,
    }
}
"""
    )
    assert (
        findings(
            tmp_path,
            FrozenOrderedDict.of({
                "Cargo.toml": MANIFEST,
                "src/lib.rs": source,
            }),
        )
        == ()
    )


def test_only_plain_by_value_copies_and_exact_wildcards(tmp_path: Path) -> None:
    source = (
        REPORT
        + """\
enum Held { Text(String), Number(u8) }
fn move_text(item: Held) {
    match item {
        Held::Text(text) if text.is_empty() => {}
        Held::Text(_) => {}
        Held::Number(_) => {}
    }
}
fn borrowed(report: &Report) {
    match report {
        Arrive(a) if *a > 6 => {}
        Arrive(_) => {}
        Leave(_) | Station(_) | Read => {}
    }
}
fn reference(report: Report) {
    match report {
        Arrive(ref a) if *a > 6 => {}
        Arrive(_) => {}
        Leave(_) | Station(_) | Read => {}
    }
}
const CODE: u8 = 2;
fn tested(report: Report, now: u8) {
    match report {
        Arrive(CODE) if now > 6 => {}
        Arrive(_) => {}
        Leave(n) if n > 1 => {}
        Leave(m) => {}
        Station(s) if s > 1 => {}
        Station(..) | Read => {}
    }
}
macro_rules! arrival { () => { Arrive(_) } }
fn expanded(report: Report) {
    match report {
        Arrive(n) if n > 0 => {}
        arrival!() => {}
        Leave(_) | Station(_) | Read => {}
    }
}
fn configured(report: Report) {
    match report {
        Arrive(n) if n > 0 => {}
        #[cfg(any())] Arrive(0) => {}
        Arrive(_) => {}
        Leave(_) | Station(_) | Read => {}
    }
}
"""
    )
    assert findings(
        tmp_path,
        FrozenOrderedDict.of({"Cargo.toml": MANIFEST, "src/lib.rs": source}),
    ) == FrozenList(
        f"src/lib.rs:{line}: guard-fallback" for line in (28, 32, 39, 46)
    )


@pytest.mark.parametrize(
    "modules",
    FrozenList((
        "mod plain; mod owned;",
        "mod owned; mod plain;",
        "mod plain; mod again;",
    )),
)
def test_reused_source_requires_one_match_per_owner(
    tmp_path: Path,
    modules: str,
) -> None:
    include = '#[path = "shared.rs"] mod events;\n'
    plain = "type Input = u8;\n" + include
    assert findings(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": modules,
            "src/plain.rs": plain,
            "src/again.rs": plain,
            "src/owned.rs": "type Input = String;\n" + include,
            "src/shared.rs": """\
enum Report { Arrive(super::Input) }
fn record(item: Report) {
    match item {
        Report::Arrive(n) if n == n => {}
        Report::Arrive(_) => {}
    }
}
""",
        }),
    ) == ("src/shared.rs:4: guard-fallback",)


def test_distinct_declarations_cannot_prove_the_same_group(
    tmp_path: Path,
) -> None:
    source = """\
#[cfg(not(test))] #[derive(PartialEq, Eq, Clone, Copy)] enum Area { A, B }
#[cfg(test)] #[derive(PartialEq, Eq, Clone, Copy)] enum Area { A, B }
enum Report { Arrive(Area), Leave(u8) }
fn record(item: Report) {
    match item {
        Report::Arrive(area) if area == Area::A => {}
        Report::Leave(n) if n == 4 => {}
        Report::Arrive(_) | Report::Leave(_) => {}
    }
}
"""
    assert findings(
        tmp_path,
        FrozenOrderedDict.of({"Cargo.toml": MANIFEST, "src/lib.rs": source}),
    ) == ("src/lib.rs:6: guard-fallback", "src/lib.rs:7: guard-fallback")


def test_external_copy_key_and_unrelated_test_owner(tmp_path: Path) -> None:
    assert (
        findings(
            tmp_path,
            FrozenOrderedDict.of({
                "Cargo.toml": MANIFEST
                + '\n[dependencies]\nkeys = { path = "keys" }\n',
                "keys/Cargo.toml": MANIFEST.replace("example", "keys"),
                "keys/src/lib.rs": "#[derive(Clone, Copy, PartialEq, Eq)] pub enum Area { A, B }",
                "tests/independent.rs": "#[test] fn unrelated() { assert_eq!(example::answer(), 3); }",
                "src/lib.rs": """\
use keys::Area;
enum Report { Arrive(Area), Leave(Area) }
use Report::Arrive as Enter;
pub fn answer() -> u8 { 3 }
fn record(item: Report) {
    match item {
        Enter(area) if area == Area::A => {}
        Report::Leave(area) if area == Area::B => {}
        Report::Arrive(_) | Report::Leave(_) => {}
    }
}
""",
            }),
        )
        == ()
    )


def guarded_arm(row: Diagnostic) -> Match:
    site = row.site
    return Match(
        path=PurePosixPath("src/lib.rs"),
        line=site.line,
        column=site.column - 1,
        end=Position(line=site.end_line, column=site.end_column - 1),
        item=UNNAMED,
        rule="guard-fallback",
        message="guard",
    )


GUARDED_PAIR: Final = (
    REPORT
    + """\
fn record(item: Report) -> u8 {
    match item {
        Arrive(n) if n > 0 => n,
        Leave(m) if m > 1 => m,
        Read => 1,
        Station(a) => a,
        Arrive(_) | Leave(_) => 0,
    }
}
"""
)


def sibling_reports(root: Path, source: str) -> FrozenList[Report]:
    project = tracked_project(
        root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    )
    reports = ok(
        analysed(real(project, tools=SUBPROCESSES)) > runtime.run(core_limit=1)
    )
    assert isinstance(reports, FrozenList)
    return reports


def test_sibling_proof_needs_fresh_unique_complete_spans(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    first, second = sibling_reports(project, GUARDED_PAIR)
    a, b = FrozenList(
        row for row in first.findings if row.rule == "guard-sibling"
    )
    one, two = guarded_arm(a), guarded_arm(b)
    digest = sha256(GUARDED_PAIR.encode()).hexdigest()

    def accepted(other: Report, *matches: Match, stamp: str = digest) -> int:
        evidence = syntax_evidence(
            FrozenList(matches),
            reports=FrozenList((first, other)),
            project=PurePosixPath(project),
            hashes=FrozenOrderedDict(((a.site.path, stamp),)),
        )
        return sum(row.rule == "guard-sibling" for row in evidence)

    assert accepted(second, one, two) == 2
    assert accepted(second, one, two, stamp="0" * 64) == 0
    assert accepted(second, one, one, two) == 0
    assert accepted(second, one) == 0
    assert accepted(second, one, amend(two, to(Match, end=None))) == 0
    assert (
        accepted(second, one, amend(two, to(Match, column=two.column + 1))) == 0
    )
    assert accepted(second, one, amend(two, to(Match, end=one.end))) == 0
    missing = amend(second, to(Report, findings=FrozenList((a,))))
    assert accepted(missing, one, two) == 0
    repeated = amend(second, to(Report, findings=FrozenList((a, b, b))))
    assert accepted(repeated, one, two) == 0
    absent = amend(second, to(Report, files=FrozenList()))
    assert accepted(absent, one, two) == 0


def test_fallback_proof_preserves_the_guard_checks(tmp_path: Path) -> None:
    source = (
        REPORT
        + """\
fn record(item: Report, time: u8) {
    match item {
        Arrive(n) if n == 2 => {}
        Leave(n) if time == 0 => {}
        Station(n) if n.is_power_of_two() => {}
        Arrive(_) | Leave(_) | Station(_) => {}
        Read => {}
    }
}
"""
    )
    assert findings(
        tmp_path,
        FrozenOrderedDict.of({"Cargo.toml": MANIFEST, "src/lib.rs": source}),
        rules=FrozenList((
            "guard-fallback",
            "guard-pattern",
            "guard-bound",
        )),
    ) == (
        "src/lib.rs:5: guard-pattern",
        "src/lib.rs:6: guard-bound",
    )


def test_alternatives_must_be_flat_distinct_and_unguarded(
    tmp_path: Path,
) -> None:
    source = (
        REPORT
        + """\
use Report::Arrive as Enter;
fn alias(report: Report) {
    match report {
        Arrive(n) if n > 0 => {}
        Enter(_) | Arrive(_) => {}
        Leave(_) | Station(_) | Read => {}
    }
}
fn nested(report: Report) {
    match report {
        Arrive(n) if n > 0 => {}
        Leave(n) if n > 0 => {}
        Station(n) if n > 0 => {}
        Arrive(_) | (Leave(_) | Station(_)) => {}
        Read => {}
    }
}
fn conditional(report: Report, time: u8) {
    match report {
        Arrive(n) if n > 0 => {}
        Arrive(_) if time > 0 => {}
        Arrive(_) => {}
        Leave(_) | Station(_) | Read => {}
    }
}
fn redirected(report: Report) {
    match report {
        Arrive(n) if n > 0 => {}
        Leave(n) if n > 0 => {}
        Arrive(0) | Leave(_) => {}
        Arrive(_) => {}
        Station(_) | Read => {}
    }
}
"""
    )
    assert findings(
        tmp_path,
        FrozenOrderedDict.of({"Cargo.toml": MANIFEST, "src/lib.rs": source}),
    ) == FrozenList(f"src/lib.rs:{line}: guard-fallback" for line in (14, 15))
