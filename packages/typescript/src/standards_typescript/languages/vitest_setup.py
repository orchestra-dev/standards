from functools import partial
from pathlib import PurePosixPath
lazy from collections.abc import Iterator
lazy from pathlib import Path

from checks.base.ast_grep import Match
from checks.base.exceptions import RULES
from checks.base.values import Failed, Reason, Verdict
from checks.languages.judging import readable, undecoded
from checks.languages.scanning import ScanPolicy, Scans, scanned
from checks.plan.declaration import Check, Context
from checks.plan.units import Units
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.effect import Effect, settled
from std.record import amend, to
from std.result import Err, Ok, Result
lazy from std.schema import Malformed

from standards_typescript.rules.vitest_setup import declared


def files(
    project: Path,
    *,
    config: str,
) -> Result[OrderedSet[PurePosixPath], Malformed]:
    if not config:
        return Ok(FrozenOrderedSet[PurePosixPath]())
    path = PurePosixPath(config)
    match readable(project, path=path):
        case Err(error):
            return Err(error)
        case loaded:
            return Ok(declared(path, text=loaded.value or ""))


def supported(
    check: Check,
    *,
    config: str,
    setup: Result[OrderedSet[PurePosixPath], Malformed],
) -> Check:
    if check.name not in {"test", "mutation"} or not config:
        return check
    match setup:
        case Err(error):
            return amend(
                check,
                to(
                    Check,
                    run=Verdict(
                        status=Failed(reason=Reason(text=error.message))
                    ),
                ),
            )
        case _:
            support = FrozenOrderedSet((PurePosixPath(config), *setup.value))
    return amend(
        check, to(Check, units=amend(check.units, to(Units, support=support)))
    )


def keyed(
    checks: OrderedSequence[Check],
    *,
    project: Path,
    config: str,
) -> Iterator[Check]:
    return (
        amend(
            check,
            to(
                Check,
                shipped=FrozenList((
                    *check.shipped,
                    (project / config).as_posix(),
                )),
            ),
        )
        if check.name == RULES and config
        else check
        for check in checks
    )


def allows(match: Match, *, setup: OrderedSet[PurePosixPath]) -> bool:
    return match.rule == "setup-from-helpers" and match.path in setup


def checked(
    context: Context,
    *,
    setup: Result[OrderedSet[PurePosixPath], Malformed],
    scans: Scans,
    selected: OrderedSequence[str],
) -> Effect[Verdict]:
    match setup:
        case Err(error):
            failure = undecoded(context, check=RULES, error=error)
            return settled(Ok(failure))
        case Ok(paths) if not paths:
            return scanned(context, scans=scans, selected=selected)
        case _:
            policy = ScanPolicy(allowed=partial(allows, setup=setup.value))
    return scanned(
        context,
        scans=scans,
        selected=selected,
        policy=policy,
    )
