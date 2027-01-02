from pathlib import Path
from typing import final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, record, to
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.git_index import project_entries
from checks.plan.selection import chosen_checks
from checks.runtime.git import worktree
from checks.runtime.runner import Attempt, Chosen, executed
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Check, Context
lazy from checks.runtime.runner import Prepared


@final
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


def fixed(*, context: Context, check: Check) -> Fixed:
    project = context.project
    before = blobs(project)
    ran = executed(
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


def refixed(
    *,
    context: Context,
    check: Check,
    earlier: Fixed,
) -> Fixed:
    later = fixed(context=context, check=check)
    return amend(
        later,
        to(
            Fixed,
            changed=earlier.changed | later.changed,
        ),
    )


def settled(
    *,
    context: Context,
    checks: Iterable[Check],
) -> Iterator[Fixed]:
    first = FrozenList.of(
        (check, fixed(context=context, check=check)) for check in checks
    )
    if not any(found.changed for _, found in first[1:]):
        return (found for _, found in first)
    return (
        refixed(context=context, check=check, earlier=earlier)
        for check, earlier in first
    )


def fixes(found: Prepared) -> OrderedSequence[Fixed]:
    session = found.session
    declared = chosen_checks(
        session.run.selection,
        checks=session.declared.checks,
    )
    return FrozenList.of(
        settled(
            context=found.project.context,
            checks=(check for check in declared if check.fix),
        )
    )
