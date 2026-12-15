import re
from pathlib import PurePosixPath
from re import Pattern
from typing import Final, final
lazy from collections.abc import Iterable

from std.collections import FrozenList
from std.record import record

from checks.rules.repository.run_steps import LiteralCondition
lazy from checks.base.collections import ReadableMapping
lazy from checks.rules.repository.run_steps import Workflow, WorkflowJob

RULE: Final = "workflows/verify-only"
SKIPPED: Final = "workflows/skipped-check"
MERGE_GROUP: Final = "merge_group"
RUN: Final = re.compile(r"\bchecks run\b")
VERIFY: Final = re.compile(r"\bchecks verify\b")
CONDITION: Final = re.compile(
    r"github\.event_name\s*(?P<sign>==|!=)\s*'(?P<event>[^']*)'",
)
FIX: Final = (
    "fix: run `checks run` locally and push its passes, and have CI run only"
    " `checks verify`"
)
PLACEHOLDER: Final = (
    "fix: put the pull request's placeholder in a workflow that triggers only"
    " on `pull_request`"
)


def allowed(job: WorkflowJob, *, every: Iterable[str]) -> FrozenList[str]:
    condition = job.condition
    if condition is LiteralCondition.DISABLED:
        return FrozenList()
    found = FrozenList(
        (match.group("sign"), match.group("event"))
        for match in CONDITION.finditer(str(condition))
    )
    wanted = FrozenList(event for sign, event in found if sign == "==")
    excluded = FrozenList(event for sign, event in found if sign == "!=")
    return FrozenList(
        event
        for event in every
        if (event in wanted or not wanted) and event not in excluded
    )


def runs(job: WorkflowJob, *, command: Pattern[str]) -> bool:
    return any(command.search(run) for step in job.steps if (run := step.run))


def ran(path: str, *, file: Workflow) -> FrozenList[str]:
    return FrozenList(
        (
            f"{path}: job `{name}` runs `checks run`, so CI runs the checks"
            f" [{RULE}]; {FIX}, or, if it can't apply, a `{RULE}` exception"
            " with its reason"
        )
        for name, job in file.jobs.items()
        if runs(job, command=RUN)
    )


def placeholders(path: str, *, file: Workflow) -> FrozenList[str]:
    every = file.events
    checks = FrozenList(
        f"{job.name or name} / "
        for name, job in file.jobs.items()
        if runs(job, command=VERIFY)
    )
    return FrozenList(
        skipped(path, job=name, title=title)
        for name, job in file.jobs.items()
        if (title := job.name or "").startswith(checks)
        and is_placeholder(job, every=every)
    )


def is_placeholder(job: WorkflowJob, *, every: Iterable[str]) -> bool:
    return (
        MERGE_GROUP in every
        and not runs(job, command=VERIFY)
        and MERGE_GROUP not in allowed(job, every=every)
    )


def skipped(path: str, *, job: str, title: str) -> str:
    return (
        f"{path}: job `{job}` reports `{title}` but skips `merge_group`, so"
        f" the merge queue counts the skipped check as passed [{SKIPPED}];"
        f" {PLACEHOLDER}, or, if it can't apply, a `{SKIPPED}` exception with"
        " its reason"
    )


@final
@record
class StepFinding:
    rule: str
    path: PurePosixPath
    line: str


def findings(files: ReadableMapping[str, Workflow]) -> FrozenList[StepFinding]:
    return FrozenList((
        *(
            StepFinding(rule=RULE, path=PurePosixPath(path), line=found)
            for path, file in files.items()
            for found in ran(path, file=file)
        ),
        *(
            StepFinding(rule=SKIPPED, path=PurePosixPath(path), line=found)
            for path, file in files.items()
            for found in placeholders(path, file=file)
        ),
    ))
