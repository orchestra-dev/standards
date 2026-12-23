from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final

from checks.base.ast_grep import Match
from checks.base.items import item_at
from std.collections import FrozenList

from standards_rust.languages.resolved_rules import adjusted
from standards_rust.rules.resolved import (
    Diagnostic,
    Report,
    Site,
    Target,
    TargetKind,
)

PROJECT: Final = PurePosixPath("/example")
SOURCE: Final = PurePosixPath("src/lib.rs")


def finding(line: int, column: int, rule: str) -> Match:
    return Match(
        path=SOURCE,
        line=line,
        column=column,
        rule=rule,
        message="",
        item=item_at(()),
    )


def proof(line: int, column: int, rule: str) -> Diagnostic:
    return Diagnostic(
        site=Site(
            path=PROJECT / SOURCE,
            line=line,
            column=column + 1,
            byte_column=column,
            end_line=line,
            end_column=column + 7,
            end_byte_column=column + 6,
        ),
        rule=rule,
        owner="",
        message="",
    )


def report(*findings: Diagnostic) -> Report:
    return Report(
        target=Target(
            source=PROJECT / SOURCE,
            manifest=PROJECT / "Cargo.toml",
            profile=TargetKind.BUILD,
            features=FrozenList(),
        ),
        package="example",
        platform="host",
        files=FrozenList((PROJECT / SOURCE,)),
        findings=FrozenList(findings),
        allowed_macros=FrozenList(),
    )


def test_cursor_proof_covers_only_the_result_loan_and_its_impl_lifetimes() -> (
    None
):
    binder = finding(4, 15, "lifetime-param")
    stored_input = finding(5, 11, "lifetime")
    impl_parameter = finding(8, 5, "lifetime-param")
    impl_argument = finding(8, 21, "lifetime")
    result = finding(9, 52, "lifetime")
    other_lifetime = finding(9, 54, "lifetime")
    wrong_rule = finding(9, 52, "lifetime-param")
    slice_storage = finding(5, 18, "slice")
    syntax = FrozenList((
        binder,
        stored_input,
        impl_parameter,
        impl_argument,
        result,
        other_lifetime,
        wrong_rule,
        slice_storage,
    ))
    evidence = report(
        proof(4, 15, "cursor-lifetime-param"),
        proof(5, 11, "cursor-lifetime"),
        proof(8, 5, "cursor-impl-parameter"),
        proof(8, 21, "cursor-impl-argument"),
        proof(9, 52, "cursor-result-loan"),
    )
    assert (
        adjusted(
            syntax, reports=FrozenList(), project=PROJECT, codecs=FrozenList()
        )
        == syntax
    )
    assert adjusted(
        syntax,
        reports=FrozenList((evidence,)),
        project=PROJECT,
        codecs=FrozenList(),
    ) == FrozenList((
        binder,
        stored_input,
        other_lifetime,
        wrong_rule,
        slice_storage,
    ))


def test_cursor_proof_needs_agreement_in_reports_covering_the_source() -> None:
    syntax = FrozenList((finding(9, 52, "lifetime"),))
    result = proof(9, 52, "cursor-result-loan")
    evidence = report(result)
    duplicate = report(result, result)
    absent = replace(evidence, files=FrozenList())
    other_target = replace(evidence.target, profile=TargetKind.TEST)
    different = replace(report(), target=other_target)
    same = replace(evidence, target=other_target)
    drifted = replace(result, site=replace(result.site, end_byte_column=59))
    conflict = replace(report(drifted), target=other_target)
    different_role = replace(result, rule="cursor-impl-argument")
    wrong_role = replace(report(different_role), target=other_target)
    assert (
        adjusted(
            syntax,
            reports=FrozenList((absent,)),
            project=PROJECT,
            codecs=FrozenList(),
        )
        == syntax
    )
    for disagreeing in (different, conflict, wrong_role, duplicate):
        assert (
            adjusted(
                syntax,
                reports=FrozenList((evidence, disagreeing)),
                project=PROJECT,
                codecs=FrozenList(),
            )
            == syntax
        )
    assert (
        adjusted(
            syntax,
            reports=FrozenList((evidence, same, absent)),
            project=PROJECT,
            codecs=FrozenList(),
        )
        == FrozenList()
    )


def test_cursor_proof_matches_character_column() -> None:
    result = finding(9, 52, "lifetime")
    at_byte_column = finding(9, 56, "lifetime")
    syntax = FrozenList((result, at_byte_column))
    evidence = proof(9, 52, "cursor-result-loan")
    unicode_site = replace(evidence.site, byte_column=56, end_byte_column=62)
    observed = report(replace(evidence, site=unicode_site))
    assert adjusted(
        syntax,
        reports=FrozenList((observed,)),
        project=PROJECT,
        codecs=FrozenList(),
    ) == FrozenList((at_byte_column,))
