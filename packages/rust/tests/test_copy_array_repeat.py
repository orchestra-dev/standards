from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final

from checks.base.ast_grep import Match
from checks.base.items import item_at
from std.collections import FrozenList, OrderedSequence

from standards_rust.languages.resolved_rules import adjusted
from standards_rust.rules.resolved import (
    Diagnostic,
    Report,
    Site,
    Target,
    TargetKind,
)

PROJECT: Final = PurePosixPath("/workspace")
SOURCE: Final = PROJECT / "src/lib.rs"
SITE: Final = Site(
    path=SOURCE,
    line=3,
    column=19,
    byte_column=20,
    end_line=3,
    end_column=28,
    end_byte_column=29,
)
PROOF: Final = Diagnostic(
    site=SITE, rule="copy-array-repeat", owner="array", message=""
)
REPEAT: Final = Match(
    path=SOURCE.relative_to(PROJECT),
    line=SITE.line,
    column=SITE.column - 1,
    rule="repeat",
    message="repeated seed",
    item=item_at(()),
)
OTHER_RULE: Final = replace(REPEAT, rule="construct-expr-cast")


def target(
    profile: TargetKind,
    *facts: Diagnostic,
    file: PurePosixPath = SOURCE,
) -> Report:
    return Report(
        target=Target(
            manifest=PROJECT / "Cargo.toml",
            source=file,
            profile=profile,
            features=FrozenList(),
        ),
        package="example",
        platform="example",
        files=FrozenList((file,)),
        findings=FrozenList(facts),
        allowed_macros=FrozenList(),
    )


def check(*reports: Report) -> OrderedSequence[Match]:
    return adjusted(
        FrozenList((REPEAT, OTHER_RULE)),
        reports=FrozenList(reports),
        project=PROJECT,
        codecs=FrozenList(),
    )


def test_unanimous_repeat_evidence_suppresses_only_the_repeat() -> None:
    build = target(TargetKind.BUILD, PROOF)
    tests = target(TargetKind.TEST, PROOF)
    assert check(build, tests) == FrozenList((OTHER_RULE,))


def test_missing_evidence_and_duplicate_facts_preserve_syntax_findings() -> (
    None
):
    build = target(TargetKind.BUILD, PROOF, PROOF)
    tests = target(TargetKind.TEST)
    assert check() == check(build, tests) == FrozenList((REPEAT, OTHER_RULE))
    assert check(build) == FrozenList((OTHER_RULE,))


def test_repeats_require_agreement_on_path_coordinate_and_owner() -> None:
    build = target(TargetKind.BUILD, PROOF)
    for different in (
        replace(PROOF, site=replace(SITE, path=PROJECT / "src/other.rs")),
        replace(PROOF, site=replace(SITE, column=SITE.column - 1)),
        replace(PROOF, owner="other"),
    ):
        assert check(build, target(TargetKind.TEST, different)) == FrozenList((
            REPEAT,
            OTHER_RULE,
        ))


def test_reports_without_file_coverage_do_not_supply_or_veto_a_proof() -> None:
    unrelated = target(TargetKind.TEST, PROOF, file=PROJECT / "src/bin/run.rs")
    build = target(TargetKind.BUILD, PROOF)
    assert check(unrelated) == FrozenList((REPEAT, OTHER_RULE))
    assert check(build, unrelated) == FrozenList((OTHER_RULE,))
