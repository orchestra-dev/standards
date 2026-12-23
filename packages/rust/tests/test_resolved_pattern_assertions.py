from dataclasses import replace
from pathlib import Path, PurePosixPath

from checks.base.ast_grep import Match
from checks.base.items import item_at
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.shells import real
from standards_testkit.worktrees import repository
from std.collections import FrozenList, FrozenOrderedSet

from standards_rust.languages.resolved_rules import LET_ELSE, adjusted
from standards_rust.rules.resolved import (
    MACRO,
    PatternAssertion,
    Report,
    Site,
    Target,
    TargetKind,
)
from tests.crates import crate


def test_pattern_assertion_requires_both_rules_and_all_file_profiles() -> None:
    project = PurePosixPath("/fixture")
    relative = PurePosixPath("tests/assertions.rs")
    path = project / relative
    statement = Site(
        path=path,
        line=1,
        column=3,
        byte_column=3,
        end_line=3,
        end_column=7,
        end_byte_column=6,
    )
    panic = Site(
        path=path,
        line=2,
        column=7,
        byte_column=6,
        end_line=2,
        end_column=33,
        end_byte_column=32,
    )
    proof = PatternAssertion(statement=statement, panic=panic)
    target = Target(
        manifest=project / "Cargo.toml",
        source=path,
        profile=TargetKind.TEST,
        features=FrozenList(),
    )
    report = Report(
        target=target,
        package="fixture",
        platform="host",
        files=FrozenList((path,)),
        findings=FrozenList(),
        allowed_macros=FrozenList(),
        pattern_assertions=FrozenList((proof,)),
    )
    sites = FrozenList(
        Match(
            path=relative,
            line=site.line,
            column=site.column - 1,
            rule=rule,
            message="fixture finding",
            item=item_at(()),
        )
        for site, rule in ((statement, LET_ELSE), (panic, MACRO))
    )
    alternate = replace(target, features=FrozenList(("other",)))
    other_test = replace(report, target=alternate)
    build = replace(report, target=replace(target, profile=TargetKind.BUILD))
    unknown = replace(other_test, pattern_assertions=FrozenList())
    assert not adjusted(
        sites,
        reports=FrozenList((report, other_test)),
        project=project,
        codecs=FrozenList(),
    )
    for evidence in ((report, build), (report, unknown), ()):
        assert (
            adjusted(
                sites,
                reports=FrozenList(evidence),
                project=project,
                codecs=FrozenList(),
            )
            == sites
        )
    for finding in sites:
        single = FrozenList((finding,))
        assert (
            adjusted(
                single,
                reports=FrozenList((report,)),
                project=project,
                codecs=FrozenList(),
            )
            == single
        )


def test_rules_coordinate_a_test_pattern_and_its_panic(tmp_path: Path) -> None:
    project = repository(tmp_path)
    crate(
        project,
        source=(
            "pub fn mixed(input: Option<u8>) -> u8 {\n"
            '    let Some(value) = input else { panic!("expected the mixed value") };\n'
            "    value\n"
            "}\n"
        ),
    )
    tests = project / "tests"
    tests.mkdir()
    _ = (tests / "observations.rs").write_text(
        """#[test]
fn admitted() {
    let Some(value) = Some(7) else { ::std::panic!("expected the observed value") };
    assert_eq!(value, 7);
}
#[test]
fn unused() {
    let Some(_value) = Some(7) else { panic!("expected a used value") };
}
#[test]
fn compound() {
    let Some(value) = Some(7) else {
        let _discarded = 1;
        panic!("expected a single action");
    };
    assert_eq!(value, 7);
}
"""
    )
    verdict = shells.checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    relevant = FrozenOrderedSet(
        (finding.rule, finding.line)
        for finding in verdict.findings
        if finding.rule in {"construct-stmt-let-else", "construct-macro"}
    )
    assert relevant == FrozenOrderedSet((
        ("construct-stmt-let-else", 2),
        ("construct-macro", 2),
        ("construct-stmt-let-else", 8),
        ("construct-macro", 8),
        ("construct-stmt-let-else", 12),
        ("construct-macro", 14),
    ))
