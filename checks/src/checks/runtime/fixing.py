from dataclasses import replace
from pathlib import Path
from typing import final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.git_index import project_entries
from checks.plan.selection import chosen_checks
from checks.runtime.git import worktree
from checks.runtime.keying import context_of
from checks.runtime.runner import Chosen, executed
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Check, Context
lazy from checks.runtime.package import Run
lazy from checks.runtime.runner import Host


@final
@record
class Fixed:
    check: str
    changed: FrozenList[str]
    verdict: Verdict
    log: str | None = None


def blobs(project: Path) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (entry.path.as_posix(), entry.blob)
        for entry in project_entries(worktree(project))
    )


def fixed(host: Host, *, context: Context, check: Check) -> Fixed:
    project = context.project
    before = blobs(project)
    ran = executed(
        host,
        context=context,
        check=replace(check, run=check.fix),
        chosen=Chosen(selected=FrozenList()),
    )
    after = blobs(project)
    changed = FrozenList(
        path for path, blob in after.items() if before.get(path) != blob
    )
    return Fixed(
        check=check.name,
        changed=changed,
        verdict=ran.verdict,
        log=ran.logged.log if ran.logged is not None else None,
    )


def refixed(
    host: Host,
    *,
    context: Context,
    check: Check,
    earlier: Fixed,
) -> Fixed:
    later = fixed(host, context=context, check=check)
    return replace(
        later,
        changed=FrozenList(
            FrozenOrderedSet((*earlier.changed, *later.changed)),
        ),
    )


def settled(
    host: Host,
    *,
    context: Context,
    checks: Iterable[Check],
) -> Iterator[Fixed]:
    first = FrozenList(
        (check, fixed(host, context=context, check=check)) for check in checks
    )
    if not any(found.changed for _, found in first[1:]):
        return (found for _, found in first)
    return (
        refixed(host, context=context, check=check, earlier=earlier)
        for check, earlier in first
    )


def fixes(started: Run, *, host: Host) -> OrderedSequence[Fixed]:
    context = context_of(started)
    declared = chosen_checks(
        started.selection,
        checks=started.package.checks(context),
    )
    return FrozenList(
        settled(
            host,
            context=context,
            checks=(check for check in declared if check.fix),
        )
    )
