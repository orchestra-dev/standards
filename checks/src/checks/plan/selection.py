from dataclasses import field, replace
from typing import Final, Literal, assert_never, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record, stateful
lazy from librarian.core.keys import Key
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.values import (
    Failed,
    Finding,
    Passed,
    Reason,
    ScopeName,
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
lazy from checks.plan.units import Keyed, Standing

type CommandMode = Literal["run", "verify", "mutate"]
type Mode = CommandMode | Literal["queue"]
type Action = Literal["run", "recorded", "recalled", "unproven", "declared"]
type Stage = Literal["fast", "slow", "all"]
type RunScope = Literal["static", "full"]

COMMAND_CHECK: Final = "command"
WHOLE: Final = ScopeName(".")
MUTATION: Final = "mutation"
TESTING: Final = FrozenOrderedSet(("test", "doctest"))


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


@final
@record
class Scoped:
    scope: ScopeName
    keyed: Keyed | None
    action: Action
    findings: FrozenList[Finding] = field(default_factory=FrozenList)

    @property
    def keys(self) -> FrozenList[Key]:
        return (
            FrozenList(self.keyed.keys.values())
            if self.keyed is not None
            else FrozenList()
        )


@final
@stateful
class Planned[T: (Check, CommandCheck)]:
    declared: T
    scopes: FrozenList[Scoped]
    results: FrozenList[CheckResult]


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
            return FrozenList(("fast",))
        case "run":
            return FrozenList(("fast", "slow"))
        case "verify" | "mutate" | "queue":
            return FrozenList(("all",))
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
        FrozenList(command_checks)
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
    offered = FrozenList(check.name for check in checks)
    return FrozenList((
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
    ))


def action(selection: Selection, *, standing: Standing | None) -> Action:
    if standing is not None and standing.passed:
        return "recorded"
    if standing is not None and standing.failed is not None:
        return "recalled"
    if selection.mode == "verify" or (
        selection.mode == "queue" and standing is None
    ):
        return "unproven"
    return "run"


def scoped_units(
    selection: Selection,
    *,
    standings: Iterable[Standing] | None,
) -> Iterator[Scoped]:
    if standings is None:
        return iter((
            Scoped(
                scope=WHOLE,
                keyed=None,
                action=action(selection, standing=None),
            ),
        ))
    return (
        Scoped(
            scope=standing.keyed.scope,
            keyed=standing.keyed,
            action=action(selection, standing=standing),
            findings=standing.findings,
        )
        for standing in standings
    )


def running(scopes: Iterable[Scoped]) -> Iterator[Scoped]:
    return (scoped for scoped in scopes if scoped.action == "run")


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
    return replace(verdict, findings=own) if own is not None else verdict


def settled_decision(action: Action) -> Recorded | Recalled | Unproven | None:
    match action:
        case "recorded":
            return Recorded()
        case "recalled":
            return Recalled()
        case "unproven":
            return Unproven()
        case "run" | "declared":
            return None
        case _:
            assert_never(action)


def settled_checks(
    project: Project,
    *,
    kind: Kind,
    name: str,
    scopes: Iterable[Scoped],
) -> Iterator[CheckResult]:
    return (
        CheckResult(
            kind=kind,
            language=project.language,
            check=name,
            scope=scoped.scope,
            keys=scoped.keys,
            decision=decision,
            findings=scoped.findings,
        )
        for scoped in scopes
        if (decision := settled_decision(scoped.action)) is not None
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
        findings=FrozenList(verdict.findings),
    )
    return Planned(
        declared=check,
        scopes=FrozenList(),
        results=FrozenList((result,)),
    )


def planned_check(
    selection: Selection,
    *,
    project: Project,
    standings: Iterable[Standing] | None,
    check: Check,
) -> Planned[Check]:
    match check.run:
        case Verdict() as verdict:
            return declared_check(project, check=check, verdict=verdict)
        case _:
            pass
    scopes = FrozenList(scoped_units(selection, standings=standings))
    return Planned(
        declared=check,
        scopes=scopes,
        results=FrozenList(
            settled_checks(
                project,
                kind="check",
                name=check.name,
                scopes=scopes,
            )
        ),
    )


def planned_command_check(
    selection: Selection,
    *,
    project: Project,
    standings: Iterable[Standing] | None,
    check: CommandCheck,
) -> Planned[CommandCheck]:
    scopes = FrozenList(scoped_units(selection, standings=standings))
    return Planned(
        declared=check,
        scopes=scopes,
        results=FrozenList(
            settled_checks(
                project,
                kind="command",
                name=check.name,
                scopes=scopes,
            )
        ),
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
            return FrozenList((reason,))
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
    match FrozenList(
        result.scope
        for result in planned.results
        if isinstance(result.decision, Unproven)
    ):
        case [first, *rest]:
            return FrozenList((
                (
                    f"{name}: {len(rest) + 1}"
                    f" subjects unproven, first {first}; fix: run checks run"
                ),
            ))
        case _:
            return FrozenList()


def standings_for[S: Iterable[Standing]](
    standings: OrderedMapping[str, S] | None,
    *,
    language: str,
    check: Check | CommandCheck,
) -> Iterable[Standing] | None:
    return (
        standings.get(declared_name(language, check=check), ())
        if standings is not None
        else None
    )


def plan[S: Iterable[Standing]](
    selection: Selection,
    *,
    project: Project,
    checks: OrderedSequence[Check],
    standings: OrderedMapping[str, S] | None,
) -> Plan:
    errors = selection_errors(selection, project=project, checks=checks)
    if errors:
        return Plan(errors=errors)
    language = project.language
    planned = FrozenList(
        planned_check(
            selection,
            project=project,
            standings=standings_for(standings, language=language, check=check),
            check=check,
        )
        for check in checks
        if chosen(selection, check=check)
    )
    command_checks = FrozenList(
        planned_command_check(
            selection,
            project=project,
            standings=standings_for(standings, language=language, check=check),
            check=check,
        )
        for check in chosen_command_checks(
            selection,
            command_checks=project.command_checks.entries,
        )
    )
    if selection.mode == "verify" and (
        errors := FrozenList(undecided((*planned, *command_checks)))
    ):
        return Plan(errors=errors)
    return Plan(checks=planned, command_checks=command_checks)
