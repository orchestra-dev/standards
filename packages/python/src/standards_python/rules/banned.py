from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable

from checks.base import ast_grep, stale
from checks.base.exceptions import RULES, Exceptions, RuleId
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record
lazy from checks.base.values import Outcome

from standards_python.rules.catalog import (
    NO_COLLECTIONS_MODULE,
    NO_TRY_EXCEPT,
    SYMBOL_RULE_IDS,
)
from standards_python.rules.hook_bases import from_own_package
from standards_python.rules.module_reach import import_findings
from standards_python.rules.source import (
    Finding,
    concluded,
    excepted,
    stale_found,
)
lazy from standards_python.rules.pyproject import ProjectRole


@final
@record
class RuleScope:
    role: ProjectRole | None = None
    shell: FrozenOrderedSet[str] = FrozenOrderedSet[str]()
    unchecked: FrozenList[str] = FrozenList[str]()


FULL_PROJECT: Final = RuleScope()


def finding(match: ast_grep.Match) -> Finding:
    return Finding(
        line=match.line,
        column=match.column,
        code=RULES,
        message=match.message,
        scope=RuleId(match.rule),
        item=match.item,
    )


def run(
    matched: OrderedSequence[ast_grep.Match],
    *,
    sources: OrderedMapping[str, str],
    exceptions: Exceptions,
    standard: Iterable[str],
    scope: RuleScope = FULL_PROJECT,
) -> Outcome:
    files = FrozenList(sources)
    imports = import_findings(sources, standard=standard)
    found = FrozenList((
        *(
            (str(match.path), finding(match))
            for match in from_own_package(matched, sources=sources)
            if scope.role != "runtime" or match.rule != NO_TRY_EXCEPT
        ),
        *(
            (path, judged)
            for path, judged in imports
            if scope.role != "runtime" or judged.scope != NO_COLLECTIONS_MODULE
        ),
    ))
    evidence = FrozenList(
        stale.Finding(
            path=PurePosixPath(path), rule=judged.key(), item=judged.item
        )
        for path, judged in found
    )
    return concluded(
        RULES,
        found=FrozenList(
            (path, judged)
            for path, judged in found
            if not excepted(path, finding=judged, exceptions=exceptions)
        ),
        stale=stale_found(
            RULES,
            paths=files,
            exceptions=replace(
                exceptions,
                entries=FrozenList(
                    entry
                    for entry in exceptions.entries
                    if entry.rule not in SYMBOL_RULE_IDS
                    and (
                        scope.role != "runtime"
                        or entry.rule
                        not in {NO_COLLECTIONS_MODULE, NO_TRY_EXCEPT}
                    )
                ),
            ),
            found=evidence,
            unchecked=scope.unchecked,
        ),
    )
