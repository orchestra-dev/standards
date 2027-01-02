from pathlib import PurePosixPath
from typing import Final, Literal, assert_never, final
lazy from collections.abc import Iterable, Iterator

from librarian.core import execution, outcomes, verification
from librarian.core.verification import ScopeName
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, field, record, stateful, to
lazy from librarian.core.keys import Key, Part
lazy from std.collections import OrderedSequence

from checks.base.values import (
    Failed,
    Finding,
    Passed,
    Reason,
    Skipped,
    Status,
    Verdict,
)
from checks.plan.command_checks import CommandCheck, CommandChecks
from checks.plan.declaration import Check, Context
from checks.plan.results import (
    CheckResult,
    Decision,
    Judged,
    Kind,
    LoggedRun,
    Recalled,
    Recorded,
    Unproven,
)

type CommandMode = Literal["run", "verify", "mutate"]
type Mode = CommandMode | Literal["queue"]
type Stage = Literal["fast", "slow", "all"]
type RunScope = Literal["static", "full"]

COMMAND_CHECK: Final = "command"
WHOLE: Final = ScopeName(".")
MUTATION: Final = "mutation"
TESTING: Final = FrozenOrderedSet("test", "doctest")


@final
@record
class Selection:
    mode: Mode = "run"
    checks: FrozenList[str] | None = None
    stage: Stage = "all"


@final
@stateful
class Project:
    language: str
    members: FrozenList[str]
    command_checks: CommandChecks
    context: Context


type Declaration = Check | CommandCheck


@final
@stateful
class Evidence:
    part: Part
    selections: FrozenOrderedDict[str, execution.Selection[Declaration]]


@final
@record
class Scoped:
    keyed: verification.Planned | None

    @property
    def scope(self) -> ScopeName:
        return self.keyed.scope if self.keyed is not None else WHOLE

    @property
    def keys(self) -> FrozenList[Key]:
        if self.keyed is not None and self.keyed.key is not None:
            return FrozenList(self.keyed.key)
        return FrozenList()


@final
@stateful
class Planned[T: (Check, CommandCheck)]:
    declared: T
    scopes: FrozenList[Scoped]
    results: OrderedSequence[CheckResult]


@final
@stateful
class Plan:
    checks: FrozenList[Planned[Check]] = field(default_factory=FrozenList)
    command_checks: FrozenList[Planned[CommandCheck]] = field(
        default_factory=FrozenList,
    )
    errors: FrozenList[str] = field(default_factory=FrozenList)


def check_name(language: str, *, check: str) -> str:
    return f"{language} {check}"


def command_check_name(language: str, *, check: CommandCheck) -> str:
    return f"{language} {COMMAND_CHECK} {check.name}"


def stages_of(mode: Mode, *, scope: RunScope = "full") -> FrozenList[Stage]:
    match mode:
        case "run" if scope == "static":
            return FrozenList("fast")
        case "run" | "queue":
            return FrozenList("fast", "slow")
        case "verify" | "mutate":
            return FrozenList("all")
        case _:
            assert_never(mode)


def chosen(selection: Selection, *, check: Check) -> bool:
    named_check = selection.checks is None or check.name in selection.checks
    if selection.mode == "mutate":
        return named_check and check.name == MUTATION
    slow = check.name in TESTING
    return (
        named_check
        and check.name != MUTATION
        and selection.stage
        in {
            "all",
            "slow" if slow else "fast",
        }
    )


def chosen_command_checks(
    selection: Selection,
    *,
    command_checks: Iterable[CommandCheck],
) -> FrozenList[CommandCheck]:
    return (
        FrozenList.of(command_checks)
        if selection.mode != "mutate" and selection.stage != "fast"
        else FrozenList()
    )


def chosen_checks(
    selection: Selection,
    *,
    checks: Iterable[Check],
) -> Iterator[Check]:
    return (check for check in checks if chosen(selection, check=check))


def selection_errors(
    selection: Selection,
    *,
    project: Project,
    checks: Iterable[Check],
) -> FrozenList[str]:
    offered = FrozenList.of(check.name for check in checks)
    return FrozenList(
        *(
            ()
            if selection.mode == "mutate"
            else project.command_checks.problems
        ),
        *(
            (
                f"the part names the check {name}, which {project.language}"
                f" has none of; fix: name one of {', '.join(offered)}"
            )
            for name in selection.checks or ()
            if name not in offered
        ),
    )


def declared_status(verdict: Verdict) -> Status:
    match verdict.status:
        case Skipped(reason=Reason(fix=str()) as reason):
            return Failed(reason=reason)
        case status:
            return status


def credited(verdict: Verdict, *, scope: str) -> Verdict:
    match verdict.unrun.get(scope):
        case Reason() as reason:
            return Verdict(status=Failed(reason=reason))
        case _:
            pass
    own = verdict.owned.get(scope)
    match verdict.status:
        case Failed() if scope in verdict.passed:
            return Verdict(status=Passed(), findings=own or FrozenList())
        case _:
            pass
    return (
        amend(verdict, to(Verdict, findings=own))
        if own is not None
        else verdict
    )


def recalled(finding: outcomes.Finding, *, part: Part) -> Finding:
    inside = finding.path.parts[len(part.path.parts) :]
    return Finding(
        rule=finding.rule,
        message=finding.message,
        path=PurePosixPath(*inside) if inside else None,
        line=finding.span.start.line if finding.span is not None else None,
    )


def settled(
    choice: verification.Decision,
    *,
    part: Part,
) -> tuple[Recorded | Recalled | Unproven, FrozenList[Finding]] | None:
    match choice.result:
        case outcomes.Passed():
            return Recorded(), FrozenList()
        case outcomes.Failed() as failure:
            return Recalled(), FrozenList.of(
                recalled(item, part=part) for item in failure.findings
            )
        case verification.Unproven():
            return Unproven(), FrozenList()
        case verification.Execute():
            return None
        case _:
            assert_never(choice.result)


def presented[T: (Check, CommandCheck)](
    check: T,
    *,
    language: str,
    evidence: Evidence | None,
) -> Planned[T]:
    if evidence is None:
        return Planned(
            declared=check,
            scopes=FrozenList(Scoped(keyed=None)),
            results=FrozenList(),
        )
    name = declared_name(language, check=check)
    match evidence.selections.get(name):
        case None:
            return Planned(
                declared=check, scopes=FrozenList(), results=FrozenList()
            )
        case selected:
            return presentation(
                check, language=language, part=evidence.part, selection=selected
            )


def presentation[T: (Check, CommandCheck)](
    check: T,
    *,
    language: str,
    part: Part,
    selection: execution.Selection[Declaration],
) -> Planned[T]:
    return Planned(
        declared=check,
        scopes=FrozenList.of(Scoped(keyed=item) for item in selection.pending),
        results=settled_results(selection, language=language, part=part),
    )


def settled_results(
    selection: execution.Selection[Declaration],
    *,
    language: str,
    part: Part,
) -> OrderedSequence[CheckResult]:
    check = selection.check
    kind: Kind = "command" if isinstance(check, CommandCheck) else "check"
    return FrozenList.of(
        CheckResult(
            language=language,
            kind=kind,
            check=check.name,
            scope=choice.item.scope,
            keys=Scoped(keyed=choice.item).keys,
            decision=decision,
            findings=findings,
        )
        for choice in selection.settled
        if (result := settled(choice, part=part))
        for decision, findings in (result,)
    )


def declared_check(
    project: Project,
    *,
    check: Check,
    verdict: Verdict,
) -> Planned[Check]:
    result = CheckResult(
        kind="check",
        language=project.language,
        check=check.name,
        scope=WHOLE,
        keys=FrozenList(),
        decision=Judged(status=declared_status(verdict)),
        findings=FrozenList.of(verdict.findings),
    )
    return Planned(
        declared=check,
        scopes=FrozenList(),
        results=FrozenList(result),
    )


def planned_check(
    check: Check,
    *,
    project: Project,
    evidence: Evidence | None,
) -> Planned[Check]:
    match check.run:
        case Verdict() as verdict:
            return declared_check(project, check=check, verdict=verdict)
        case _:
            return presented(
                check, language=project.language, evidence=evidence
            )


def explanation(reason: Reason | None) -> str:
    return reason.text if reason is not None else "no reason given"


def fix_of(reason: Reason | None) -> str:
    fix = reason.fix if reason is not None else None
    return fix or "repair what the check names, then verify again"


def results_of(
    planned: Iterable[Planned[Check] | Planned[CommandCheck]],
) -> Iterator[CheckResult]:
    return (result for check in planned for result in check.results)


def failed_reason(decision: Decision) -> FrozenList[Reason | None]:
    match decision:
        case Judged(status=Failed(reason=reason)):
            return FrozenList(reason)
        case Judged() | LoggedRun() | Recorded() | Recalled() | Unproven():
            return FrozenList()
        case _:
            assert_never(decision)


def undecided(
    planned: Iterable[Planned[Check] | Planned[CommandCheck]],
) -> Iterator[str]:
    return (
        (
            f"{result.check} failed without running, so no recorded pass can"
            f" prove it: {explanation(reason)}; fix: {fix_of(reason)}"
        )
        for result in results_of(planned)
        for reason in failed_reason(result.decision)
    )


def declared_name(language: str, *, check: Check | CommandCheck) -> str:
    match check:
        case CommandCheck():
            return command_check_name(language, check=check)
        case Check():
            return check_name(language, check=check.name)
        case _:
            assert_never(check)


def unproven(
    language: str,
    *,
    planned: Planned[Check] | Planned[CommandCheck],
) -> FrozenList[str]:
    name = declared_name(language, check=planned.declared)
    match FrozenList.of(
        result.scope
        for result in planned.results
        if isinstance(result.decision, Unproven)
    ):
        case [first, *rest]:
            return FrozenList(
                (
                    f"{name}: {len(rest) + 1}"
                    f" subjects unproven, first {first}; fix: run checks run"
                ),
            )
        case _:
            return FrozenList()


def plan(
    selection: Selection,
    *,
    project: Project,
    checks: OrderedSequence[Check],
    evidence: Evidence | None,
) -> Plan:
    errors = selection_errors(selection, project=project, checks=checks)
    if errors:
        return Plan(errors=errors)
    planned = FrozenList.of(
        planned_check(check, project=project, evidence=evidence)
        for check in chosen_checks(selection, checks=checks)
    )
    command_checks = FrozenList.of(
        presented(check, language=project.language, evidence=evidence)
        for check in chosen_command_checks(
            selection,
            command_checks=project.command_checks.entries,
        )
    )
    if selection.mode == "verify" and (
        errors := FrozenList.of(undecided((*planned, *command_checks)))
    ):
        return Plan(errors=errors)
    return Plan(checks=planned, command_checks=command_checks)
