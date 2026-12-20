from dataclasses import replace
from functools import partial
from pathlib import PurePosixPath
lazy from collections.abc import Iterator
lazy from pathlib import Path

from checks.base.ast_grep import Match
from checks.base.exceptions import RULES
from checks.base.values import Verdict
from checks.languages.judging import readable, undecoded
from checks.languages.scanning import ScanPolicy, Scans, scanned
from checks.plan.declaration import Check, Context
from std.collections import FrozenList, OrderedSequence, OrderedSet
from std.result import Err

from standards_typescript.rules.vitest_setup import declared


def keyed(
    checks: OrderedSequence[Check],
    *,
    project: Path,
    config: str,
) -> Iterator[Check]:
    return (
        replace(
            check,
            shipped=FrozenList((*check.shipped, (project / config).as_posix())),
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
    config: str,
    scans: Scans,
    selected: OrderedSequence[str],
) -> Verdict:
    if not config:
        return scanned(context, scans=scans, selected=selected)
    path = PurePosixPath(config)
    match readable(context.project, path=path):
        case Err(error):
            return undecoded(context, check=RULES, error=error)
        case loaded:
            setup = declared(path, text=loaded.value or "")
    return scanned(
        context,
        scans=scans,
        selected=selected,
        policy=ScanPolicy(allowed=partial(allows, setup=setup)),
    )
