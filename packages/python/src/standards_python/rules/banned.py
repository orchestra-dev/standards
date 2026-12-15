from dataclasses import replace
from pathlib import PurePosixPath
lazy from collections.abc import Iterable

from checks.base import ast_grep, stale
from checks.base.exceptions import RULES, Exceptions, RuleId
from std.collections import FrozenList, OrderedMapping, OrderedSequence
lazy from checks.base.values import Outcome

from standards_python.rules.catalog import (
    NO_COLLECTIONS_MODULE,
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
    role: ProjectRole | None = None,
) -> Outcome:
    files = FrozenList(sources)
    imports = import_findings(sources, standard=standard)
    found = FrozenList((
        *(
            (str(match.path), finding(match))
            for match in from_own_package(matched, sources=sources)
        ),
        *(
            (path, judged)
            for path, judged in imports
            if role != "runtime" or judged.scope != NO_COLLECTIONS_MODULE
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
                        role != "runtime" or entry.rule != NO_COLLECTIONS_MODULE
                    )
                ),
            ),
            found=evidence,
        ),
    )
