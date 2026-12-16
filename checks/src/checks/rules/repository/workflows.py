import re
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from checks.base import values
from checks.base.items import UNNAMED
from checks.base.schema import Records, Schema, Wanted, decoded
from checks.base.stale import Finding, issue_line, stale_exceptions
from checks.base.values import Outcome, summarized
from checks.rules.repository import run_steps, verify_only
from checks.rules.repository.run_steps import STEP_FILE
from checks.rules.repository.verify_only import StepFinding
lazy from checks.base.exceptions import Exceptions, Issue

SHELLCHECK_CODE: Final = re.compile(r"\bSC\d+\b")


@final
@record
class ActionlintError:
    message: str
    filepath: str
    line: int
    column: int
    kind: str


def actionlint_failed(status: int, *, errors: str) -> bool:
    return status > 1 or (status == 1 and not errors)


ACTIONLINT_ERROR: Final[Schema[ActionlintError]] = Schema(
    name="ActionlintError",
)


def reported_lines(errors: str) -> Iterator[str]:
    return (line for line in errors.splitlines() if line)


def wanted(
    errors: str, *, files: OrderedMapping[str, str]
) -> FrozenList[Wanted]:
    return FrozenList((
        *(
            Wanted(schema=ACTIONLINT_ERROR, text=line)
            for line in reported_lines(errors)
        ),
        *(Wanted(schema=STEP_FILE, text=text) for text in files.values()),
    ))


def rule_of(error: ActionlintError) -> str:
    code = SHELLCHECK_CODE.search(error.message)
    if error.kind == "shellcheck" and code:
        return f"workflows/shellcheck/{code[0]}"
    return f"workflows/{error.kind}"


def reported(error: ActionlintError) -> str:
    rule = rule_of(error)
    filepath = error.filepath
    return (
        f"{filepath}:{error.line}:{error.column}:"
        f" {error.message} [{rule}]; fix: correct the workflow as"
        f" actionlint says, or, if it can't apply, a `{rule}` exception with"
        " its reason"
    )


def step_findings(
    files: OrderedMapping[str, str],
    *,
    records: Records,
) -> FrozenList[StepFinding]:
    parsed = FrozenOrderedDict(
        (path, found.value)
        for path, text in files.items()
        if isinstance(
            found := decoded(records, schema=STEP_FILE, source=text),
            Ok,
        )
    )
    return FrozenList((
        *(
            StepFinding(
                rule=run_steps.RULE,
                path=PurePosixPath(path),
                line=found,
            )
            for path, file in parsed.items()
            for found in run_steps.findings(path, file=file)
        ),
        *verify_only.findings(parsed),
    ))


def stale(
    exceptions: Exceptions,
    *,
    errors: Iterable[ActionlintError],
    steps: Iterable[StepFinding],
) -> FrozenList[Issue]:
    return FrozenList(
        stale_exceptions(
            FrozenList(
                entry
                for entry in exceptions.entries
                if entry.rule.startswith("workflows/")
            ),
            found=FrozenList((
                *(
                    Finding(
                        path=PurePosixPath(error.filepath),
                        rule=rule_of(error),
                        item=UNNAMED,
                    )
                    for error in errors
                ),
                *(
                    Finding(path=step.path, rule=step.rule, item=UNNAMED)
                    for step in steps
                ),
            )),
        )
    )


def run(
    errors: str,
    *,
    files: OrderedMapping[str, str],
    exceptions: Exceptions,
    records: Records,
) -> Result[Outcome, Malformed]:
    found = collected(
        FrozenList(
            decoded(records, schema=ACTIONLINT_ERROR, source=line)
            for line in reported_lines(errors)
        ),
    )
    if isinstance(found, Err):
        return Err(found.error)
    parsed = found.value
    steps = step_findings(files, records=records)
    kept = FrozenList(
        error
        for error in parsed
        if not exceptions.covers(
            rule_of(error),
            path=error.filepath,
            item=UNNAMED,
        )
    )
    unexcepted = FrozenList(
        step
        for step in steps
        if not exceptions.covers(step.rule, path=str(step.path), item=UNNAMED)
    )
    lines = FrozenList((
        *map(reported, kept),
        *(step.line for step in unexcepted),
        *map(issue_line, stale(exceptions, errors=parsed, steps=steps)),
    ))
    return Ok(
        replace(
            summarized(lines),
            findings=FrozenList((
                *(
                    values.Finding(
                        rule=rule_of(error),
                        message=error.message,
                        path=PurePosixPath(error.filepath),
                        line=error.line,
                    )
                    for error in kept
                ),
                *(
                    values.Finding(
                        rule=step.rule,
                        message=step.line.removeprefix(f"{step.path}: "),
                        path=PurePosixPath(str(step.path)),
                    )
                    for step in unexcepted
                ),
            )),
        ),
    )
