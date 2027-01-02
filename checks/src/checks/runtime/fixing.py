from functools import partial
from pathlib import Path

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import do
from std.record import amend, record, to
from std.stream import streamed
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.effect import Effect, Scope, Steps

from checks.base.git_index import project_entries
from checks.plan.selection import chosen_checks
from checks.runtime.git import worktree
from checks.runtime.runner import Attempt, Chosen, executed
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Check, Context
lazy from checks.runtime.runner import Prepared


@record
class Fixed:
    check: str
    changed: FrozenOrderedSet[str]
    verdict: Verdict
    log: str | None = None


def blobs(project: Path) -> OrderedMapping[str, str]:
    return FrozenOrderedDict.of_pairs(
        (entry.path.as_posix(), entry.blob)
        for entry in project_entries(worktree(project))
    )


@do
def fixed(check: Check, *, context: Context) -> Steps[Fixed, OSError, Scope]:
    project = context.project
    before = blobs(project)
    ran = yield from executed(
        attempt=Attempt(context=context),
        check=amend(check, to(Check, run=check.fix or check.run)),
        chosen=Chosen(selected=FrozenOrderedSet()),
    )
    after = blobs(project)
    changed = FrozenOrderedSet.of(
        path for path, blob in after.items() if before.get(path) != blob
    )
    return Fixed(
        check=check.name,
        changed=changed,
        verdict=ran.verdict,
        log=ran.logged.log if ran.logged is not None else None,
    )


@do
def refixed(
    found: tuple[Check, Fixed],
    *,
    context: Context,
) -> Steps[Fixed, OSError, Scope]:
    check, earlier = found
    later = yield from fixed(check, context=context)
    return amend(
        later,
        to(
            Fixed,
            changed=earlier.changed | later.changed,
        ),
    )


@do
def settled(
    checks: OrderedSequence[Check],
    *,
    context: Context,
) -> Steps[OrderedSequence[Fixed], OSError, Scope]:
    fixing = streamed(checks) >> partial(fixed, context=context)
    first = yield from (fixing ^ FrozenList)
    if not any(found.changed for found in first[1:]):
        return first
    again = streamed(FrozenList.of(zip(checks, first, strict=True)))
    second = yield from (
        again >> partial(refixed, context=context) ^ FrozenList
    )
    return second


def fixes(
    found: Prepared,
) -> Effect[OrderedSequence[Fixed], OSError, Scope]:
    session = found.session
    declared = chosen_checks(
        session.run.selection,
        checks=session.declared.checks,
    )
    wanted = FrozenList.of(check for check in declared if check.fix)
    return settled(wanted, context=found.project.context)
