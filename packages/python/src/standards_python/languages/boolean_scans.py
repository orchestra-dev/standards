from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import Final, final
lazy from pathlib import PurePosixPath

import checks
import std
from checks.base.comments import ParseStatus
from checks.base.git_index import tracked
from checks.languages.judging import decoded_text
from checks.plan.receipts import IMPORTED
from checks.runtime.keying import tracked_snapshot
from checks.runtime.queue_evidence import DIRECTORY
from librarian.shell.interfaces.verification import (
    PythonCleanEnforcement,
    PythonScanCompletion,
    python_clean_plan,
)
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Steps, collected, do
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.plan.declaration import Context
lazy from librarian.shell.interfaces.verification import PythonCleanPlan
lazy from std.collections import OrderedSequence

from standards_python.languages.boolean_observations import (
    DESTINATION,
    RUNNER,
    observations,
)
from standards_python.languages.sourced import (
    declared_exceptions,
    module_index,
    pyproject_loaded,
)
from standards_python.rules import bool_rules, purity

IMPLEMENTATIONS: Final = FrozenList((
    Path(__file__).parent.parent,
    Path(checks.__file__).parent,
    Path(std.__file__).parent,
))
SHARED: Final = FrozenOrderedSet((
    "CI",
    "GITHUB_ACTIONS",
    "GITHUB_EVENT_NAME",
    DIRECTORY,
    IMPORTED,
))


@final
@record
class Policy:
    roles: FrozenOrderedDict[PurePosixPath, str]
    exceptions: Exceptions


@do
def policy_of(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> Steps[Policy, Malformed]:
    manifest = yield from pyproject_loaded(context.project)
    exceptions = yield from declared_exceptions(context)
    shell = FrozenOrderedSet(purity.shell_paths(manifest, paths=files))
    return Policy(
        roles=FrozenOrderedDict(
            (path, "shell" if path in shell else "ordinary")
            for path in FrozenOrderedSet(files)
        ),
        exceptions=exceptions,
    )


def enforcement(context: Context) -> PythonCleanEnforcement:
    match context.snapshot:
        case Ok() if (
            context.mode == "run"
            and not any(name in context.environment for name in SHARED)
            and context.environment.get(DESTINATION)
            and context.environment.get(RUNNER)
        ):
            return PythonCleanEnforcement.ENFORCED
        case _:
            return PythonCleanEnforcement.UNENFORCED


def failed_read(error: OSError) -> Malformed:
    return Malformed(message=str(error))


@do
def check_file(
    root: Path,
    *,
    plan: PythonCleanPlan,
    path: PurePosixPath,
    role: str,
) -> Steps[
    tuple[PurePosixPath, bool_rules.FileScan | bool_rules.Reused], Malformed
]:
    decision = plan.decisions.get(path)
    if decision is not None and decision.reuse:
        return path, bool_rules.Reused()
    data = yield from plan.read_file(path).failing_as(failed_read)
    text = yield from decoded_text(data, path=path)
    index = module_index(root, modules=plan.reader(path))
    scan = bool_rules.file_findings(
        root,
        path=path,
        text=text,
        index=index,
        excluded=FrozenOrderedSet((bool_rules.RecordForm.TYPED_DICT,))
        if role == "shell"
        else bool_rules.NO_EXCLUSIONS,
    )
    plan.report(
        path,
        completion=PythonScanCompletion.COMPLETE
        if scan.parse_status is ParseStatus.COMPLETE
        else PythonScanCompletion.INCOMPLETE,
        findings=len(scan.findings),
    )
    return path, scan


def stable(context: Context) -> bool:
    match context.snapshot:
        case Ok(snapshot):
            return tracked_snapshot(context.project) == Ok(tracked(snapshot))
        case _:
            return False


@do
def judge(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    toolchain: str,
) -> Steps[bool_rules.Scan, Malformed]:
    root = context.project.absolute()
    policy = yield from policy_of(context, files=files)
    enforced = enforcement(context)
    started = monotonic()
    plan = python_clean_plan(
        root,
        files=policy.roles,
        policy=repr((toolchain, FrozenList(sorted(policy.exceptions.skipped)))),
        implementations=IMPLEMENTATIONS,
        enforced=enforced,
    )
    planned = monotonic()
    found = yield from collected(
        check_file(root, plan=plan, path=path, role=role)
        for path, role in policy.roles.items()
    )
    scanned = monotonic()
    if (
        enforced is PythonCleanEnforcement.ENFORCED
        and (
            not stable(context) or policy_of(context, files=files) != Ok(policy)
        )
    ) or not plan.finish():
        failure = yield from Err(
            Malformed(
                message="Boolean check inputs changed during execution. Verify the current checkout."
            )
        )
        return failure
    result = bool_rules.Scan(
        files=FrozenOrderedDict(found),
        reasons=FrozenOrderedDict(
            (path, decision.reason) for path, decision in plan.decisions.items()
        ),
        exceptions=policy.exceptions,
    )
    if enforced is PythonCleanEnforcement.UNENFORCED:
        return result
    rows = observations(
        context,
        plan=plan,
        scan=result,
        validation_seconds=(planned - started) + (monotonic() - scanned),
    )
    return replace(result, observations="".join(rows))
