from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple
lazy from collections.abc import Iterable, Iterator

from librarian.core import execution, outcomes, tree, units, verification
from librarian.core.holds import Commit
from librarian.core.keys import Key, Part, Version
from librarian.core.verification import ScopeName
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import NO_REPOSITORY, PINS
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.record import amend, to

from checks.base.values import (
    Failed,
    Finding,
    Passed,
    Reason,
    Skipped,
    Verdict,
)
from checks.plan.command_checks import CommandCheck, CommandChecks
from checks.plan.declaration import Check, Command, Context
from checks.plan.results import Kind, Status
from checks.plan.selection import (
    Declaration,
    Evidence,
    Plan,
    Project,
    Selection,
    chosen_checks,
    credited,
    declared_name,
    plan,
    unproven,
)
from checks.plan.stream import CheckLine, check_line
lazy from checks.plan.selection import Mode, Stage

TRUE: Final = Command(argv=FrozenList("true"))
COMMIT: Final = Selection()
VERIFY: Final = Selection(mode="verify")
CONTEXT: Final = Context(
    project=Path("/project"),
    standards=Path("/standards"),
    pins=PINS,
    snapshot=NO_REPOSITORY,
    logs=Path("/logs"),
)
ROOT: Final = "."
CRATE: Final = "crate"


def check(name: str) -> Check:
    return Check(name=name, run=TRUE, checkers=FrozenList())


def command_check(name: str) -> CommandCheck:
    return CommandCheck(name=name, command=FrozenList(f"tools/{name}.sh"))


def project(
    *command_checks: str,
    problems: Iterable[str] = (),
) -> Project:
    return Project(
        language="rust",
        members=FrozenList("proto", "client"),
        command_checks=CommandChecks(
            entries=FrozenList.of(map(command_check, command_checks)),
            problems=FrozenList.of(problems),
        ),
        context=CONTEXT,
    )


class Held(NamedTuple):
    check: str
    keyed: verification.Planned


def unit(check: str, key: str, *, scope: str = ROOT) -> Held:
    ruled = units.Check(
        tool=units.Tool(name=units.ToolName(check), version=Version("1")),
        rule=units.RuleTool(id=units.RuleId(check)),
        config=FrozenList(),
        reach=units.Local(),
    )
    return Held(
        check=check,
        keyed=verification.Planned(
            scope=ScopeName(scope),
            unit=units.Unit(check=ruled, subject=units.Whole()),
            fingerprint=Key(key),
            required=None,
        ),
    )


class Proof(NamedTuple):
    declared: verification.Plan
    recorded: FrozenOrderedDict[Key, outcomes.Noted | None]


def passes(
    *held: Held,
    recorded: Iterable[str] = (),
) -> Proof:
    names = FrozenOrderedSet.of(each.check for each in held)
    return Proof(
        declared=verification.Plan(
            part=Part(path=tree.ROOT),
            checks=FrozenOrderedDict.of_pairs(
                (
                    name,
                    FrozenList.of(
                        each.keyed for each in held if each.check == name
                    ),
                )
                for name in names
            ),
        ),
        recorded=FrozenOrderedDict.of_pairs(
            (
                Key(key),
                outcomes.Observed(
                    commit=Commit("base"), outcome=outcomes.Passed()
                ),
            )
            for key in recorded
        ),
    )


def supplied(
    proof: Proof,
    *,
    purpose: verification.Purpose,
    offered: Iterable[Declaration],
) -> Evidence:
    named = FrozenOrderedDict.of_pairs(
        (declared_name("rust", check=each), each) for each in offered
    )
    decisions = verification.decisions(
        proof.declared, purpose=purpose, noted=proof.recorded
    )
    return Evidence(
        part=proof.declared.part,
        selections=FrozenOrderedDict.of_pairs(
            (
                name,
                execution.Selection[Declaration](
                    name=name,
                    check=declared,
                    settled=FrozenList.of(
                        item
                        for item in work
                        if not isinstance(item.result, verification.Execute)
                    ),
                    pending=FrozenList.of(
                        item.item
                        for item in work
                        if isinstance(item.result, verification.Execute)
                    ),
                ),
            )
            for name, work in decisions.items()
            if (declared := named.get(name)) is not None
        ),
    )


def planned(
    arguments: Selection,
    checks: Iterable[Check],
    proof: Proof | None,
    within: Project | None = None,
) -> Plan:
    purpose = (
        verification.Verify()
        if arguments.mode == "verify"
        else verification.Execute()
    )
    declared = within or project()
    tests = FrozenList.of(checks)
    offered = FrozenList[Declaration](*tests, *declared.command_checks.entries)
    evidence = (
        supplied(proof, purpose=purpose, offered=offered)
        if proof is not None
        else None
    )
    found = plan(
        arguments,
        project=declared,
        checks=tests,
        evidence=evidence,
    )
    assert_lines_name_the_fix(found.errors)
    return found


def ran(found: Plan) -> Iterator[tuple[str, FrozenList[str]]]:
    return (
        (each.declared.name, FrozenList.of(scoped.scope for scoped in scopes))
        for each in (*found.checks, *found.command_checks)
        if (scopes := each.scopes)
    )


def results(found: Plan) -> Iterator[CheckLine]:
    return (
        check_line(result)
        for check in (*found.checks, *found.command_checks)
        for result in check.results
    )


def result(
    name: str,
    scope: str,
    key: str | None,
    status: Status,
    kind: Kind = "check",
) -> CheckLine:
    return CheckLine(
        language="rust",
        kind=kind,
        check=name,
        scope=ScopeName(scope),
        key=key,
        status=status,
        reason=None,
        logged=None,
        findings=FrozenList(),
    )


def test_checks_selects_the_named_checks_in_the_declared_order() -> None:
    checks = (check("format"), check("lint"), check("types"))
    arguments = amend(
        COMMIT, to(Selection, checks=FrozenList("types", "format"))
    )
    evidence = passes(unit("rust format", "k1"), unit("rust types", "k2"))
    found = planned(
        arguments,
        checks,
        evidence,
    )
    assert FrozenList.of(ran(found)) == (("format", (".",)), ("types", (".",)))


def test_an_empty_checks_selection_plans_no_check_and_is_no_error() -> None:
    arguments = amend(COMMIT, to(Selection, checks=FrozenList()))
    evidence = passes(unit("rust command e", "k1"))
    found = planned(
        arguments,
        (check("lint"),),
        evidence,
        project("e"),
    )
    assert found.errors == ()
    assert found.checks == ()
    assert FrozenList.of(ran(found)) == (("e", (".",)),)


def test_an_unknown_check_is_an_error_naming_the_checks_before_any_runs() -> (
    None
):
    checks = (check("format"), check("mutation"))
    arguments = amend(
        COMMIT, to(Selection, checks=FrozenList("format", "nope", "typo"))
    )
    found = planned(arguments, checks, passes(), project("e"))
    assert not found.checks
    assert not found.command_checks
    assert found.errors == (
        (
            "the part names the check nope, which rust has none of; fix:"
            " name one of format, mutation"
        ),
        (
            "the part names the check typo, which rust has none of; fix:"
            " name one of format, mutation"
        ),
    )


def test_a_problem_of_checks_toml_is_an_error_before_any_check_runs() -> None:
    problem = "checks.toml: check 1 has no command; fix: set `command`"
    within = project("a", problems=(problem,))
    found = planned(COMMIT, (check("lint"),), passes(), within)
    assert not found.checks
    assert not found.command_checks
    assert found.errors == (problem,)


def test_a_recorded_key_proves_its_unit_and_only_the_others_run() -> None:
    evidence = passes(
        unit("rust lint", "k1"),
        unit("rust lint", "k2", scope=CRATE),
        unit("rust types", "k3"),
        recorded=("k1", "k3"),
    )
    found = planned(
        COMMIT,
        (check("lint"), check("types")),
        evidence,
    )
    assert FrozenList.of(results(found)) == (
        result("lint", ".", "k1", "recorded"),
        result("types", ".", "k3", "recorded"),
    )
    lint, _ = found.checks
    [pending] = lint.scopes
    assert pending.keys == ("k2",)
    assert FrozenList.of(ran(found)) == (("lint", ("crate",)),)


def test_a_check_with_no_unit_has_nothing_to_run_or_prove() -> None:
    [lint] = planned(COMMIT, (check("lint"),), passes()).checks
    assert lint.scopes == ()


def test_without_librarian_every_check_runs_once_without_a_key() -> None:
    found = planned(COMMIT, (check("lint"),), None, project("a"))
    assert FrozenList.of(ran(found)) == (("lint", (".",)), ("a", (".",)))
    assert all(
        not scope.keys
        for check in (*found.checks, *found.command_checks)
        for scope in check.scopes
    )


def test_verifying_reports_each_unit_without_a_recorded_pass_as_unproven() -> (
    None
):
    evidence = passes(
        unit("rust lint", "k1"),
        unit("rust types", "k2"),
        unit("rust command a", "k3"),
        unit("rust command b", "k4"),
        recorded=("k2", "k4"),
    )
    found = planned(
        VERIFY,
        (check("lint"), check("types")),
        evidence,
        project("a", "b"),
    )
    assert FrozenList.of(ran(found)) == ()
    assert FrozenList.of(results(found)) == (
        result("lint", ".", "k1", "unproven"),
        result("types", ".", "k2", "recorded"),
        result("a", ".", "k3", "unproven", "command"),
        result("b", ".", "k4", "recorded", "command"),
    )


def test_the_unproven_units_of_a_check_are_told_once_with_the_first() -> None:
    evidence = passes(
        unit("rust lint", "k1", scope=CRATE),
        unit("rust lint", "k2"),
        unit("rust types", "k3"),
        recorded=("k3",),
    )
    found = planned(
        VERIFY,
        (check("lint"), check("types")),
        evidence,
    )
    lint, types = found.checks
    lines = (*unproven("rust", planned=lint), *unproven("rust", planned=types))
    assert lines == (
        "rust lint: 2 subjects unproven, first crate; fix: run checks run",
    )
    assert_lines_name_the_fix(lines)


def test_a_check_declared_failed_cannot_be_planned_from_recorded_passes() -> (
    None
):
    checks = (
        check("lint"),
        Check(
            name="core",
            run=Verdict(status=Failed(reason=Reason(text="no metadata"))),
            checkers=FrozenList(),
        ),
        Check(
            name="fork",
            run=Verdict(
                status=Skipped(reason=Reason(text="none", fix="use it")),
            ),
            checkers=FrozenList(),
        ),
        Check(name="bare", run=Verdict(status=Failed()), checkers=FrozenList()),
    )
    proof = passes(unit("rust lint", "k1"))
    unprovable = "failed without running, so no recorded pass can prove it:"
    repair = "fix: repair what the check names, then verify again"
    core = f"core {unprovable} no metadata; {repair}"
    fork = f"fork {unprovable} none; fix: use it"
    bare = f"bare {unprovable} no reason given; {repair}"
    assert planned(VERIFY, checks[:1], proof).errors == ()
    found = planned(VERIFY, checks, proof)
    assert not found.checks
    assert not found.command_checks
    assert found.errors == (core, fork, bare)


def test_a_declared_verdict_is_never_keyed_looked_up_or_run() -> None:
    verdict = Verdict(status=Skipped(reason=Reason(text="no uv.lock")))
    checks = (Check(name="types", run=verdict, checkers=FrozenList()),)
    proof = passes(unit("rust types", "k1"), recorded=("k1",))
    for arguments in (COMMIT, VERIFY):
        found = planned(arguments, checks, proof)
        assert FrozenList.of(ran(found)) == ()
        assert FrozenList.of(results(found)) == (
            amend(
                result("types", ".", None, "skipped"),
                to(
                    CheckLine,
                    reason=Reason(text="no uv.lock", fix=None),
                ),
            ),
        )


def test_a_declared_verdict_reports_its_status_reason_and_findings() -> None:
    finding = Finding(
        rule="doc-links",
        message="broken link",
        path=PurePosixPath("README.md"),
        line=3,
    )
    verdict = Verdict(
        status=Failed(reason=Reason(text="cargo metadata failed", fix=None)),
        findings=FrozenList(finding),
    )
    found = planned(
        COMMIT,
        (Check(name="types", run=verdict, checkers=FrozenList()),),
        passes(),
    )
    assert FrozenList.of(results(found)) == (
        amend(
            result("types", ".", None, "failed"),
            to(
                CheckLine,
                reason=Reason(text="cargo metadata failed", fix=None),
                findings=FrozenList(finding),
            ),
        ),
    )


def test_the_chosen_checks_are_the_named_checks() -> None:
    lint, types, format_ = check("lint"), check("types"), check("format")
    checks = (lint, types, format_)
    assert FrozenList.of(chosen_checks(COMMIT, checks=checks)) == checks
    named = Selection(checks=FrozenList("format", "types"))
    assert FrozenList.of(chosen_checks(named, checks=checks)) == (
        types,
        format_,
    )
    assert FrozenList.of(chosen_checks(COMMIT, checks=())) == ()


def stage_running(stage: Stage, *, mode: Mode = "run") -> Iterator[str]:
    checks = (check("rules"), check("test"), check("lint"), check("mutation"))
    found = planned(
        Selection(mode=mode, stage=stage),
        checks,
        None,
        project("cases"),
    )
    return (name for name, _ in ran(found))


def test_the_fast_stage_runs_what_the_slow_stage_leaves() -> None:
    assert FrozenList.of(stage_running("fast")) == ("rules", "lint")
    assert FrozenList.of(stage_running("slow")) == ("test", "cases")
    assert FrozenList.of(stage_running("all")) == (
        "rules",
        "test",
        "lint",
        "cases",
    )
    assert FrozenList.of(stage_running("all", mode="mutate")) == ("mutation",)


def test_a_failed_verdict_that_passed_the_scope_credits_it() -> None:
    failed = Verdict(
        status=Failed(reason=Reason(text="a is broken", fix="fix a")),
        findings=FrozenList(
            Finding(
                rule="broken",
                message="a is broken",
                path=PurePosixPath("a.py"),
                line=1,
            )
        ),
        passed=FrozenOrderedSet("b"),
    )
    assert credited(failed, scope="b") == Verdict(status=Passed())
    assert credited(failed, scope="a") == failed
    skipped = Skipped(reason=Reason(text="not run"))
    assert (
        credited(amend(failed, to(Verdict, status=skipped)), scope="b").status
        == skipped
    )
    passed = Verdict(status=Passed(), passed=FrozenOrderedSet("b"))
    assert credited(passed, scope="b") is passed


def test_a_failed_scope_reports_only_the_findings_the_verdict_gives_it() -> (
    None
):
    own = Finding(
        rule="mutation",
        message="a survived",
        path=PurePosixPath("a.py"),
    )
    failed = Verdict(
        status=Failed(),
        findings=FrozenList(
            own,
            Finding(
                rule="mutation",
                message="c survived",
                path=PurePosixPath("c.py"),
            ),
        ),
        passed=FrozenOrderedSet("b"),
        owned=FrozenOrderedDict.of({"a.py": FrozenList(own)}),
    )
    assert credited(failed, scope="a.py") == amend(
        failed, to(Verdict, findings=FrozenList(own))
    )
    assert credited(failed, scope="b") == Verdict(status=Passed())
    assert credited(failed, scope="c.py") is failed


def test_a_passed_scope_keeps_the_findings_the_verdict_gives_it() -> None:
    own = Finding(
        rule="mutation",
        message="b survived",
        path=PurePosixPath("b.py"),
    )
    owned = FrozenOrderedDict.of({"b.py": FrozenList(own)})
    failed = Verdict(
        status=Failed(), passed=FrozenOrderedSet("b.py"), owned=owned
    )
    assert credited(failed, scope="b.py") == Verdict(
        status=Passed(),
        findings=FrozenList(own),
    )
    passed = Verdict(status=Passed(), findings=FrozenList(own), owned=owned)
    assert credited(passed, scope="b.py") == passed
    assert credited(passed, scope="c.py") is passed
