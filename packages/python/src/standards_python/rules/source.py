import ast
from ast import (
    AST,
    Attribute,
    Call,
    Dict,
    Expression,
    Name,
    arg,
    expr,
    parse,
    stmt,
)
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import checks.base.stale
from checks.base import values
from checks.base.exceptions import (
    EXCEPTIONS,
    RULES,
    ExceptionEntry,
    Exceptions,
    Issue,
    python_finding_key,
)
from checks.base.items import UNNAMED, ItemName
from checks.base.stale import issue_line, stale_exceptions
from checks.base.values import Outcome, summarized
from std.collections import FrozenList, OrderedMapping, OrderedSequence
from std.record import amend, record, to
from std.result import Ok, catching
lazy from checks.base.exceptions import ExceptionKey, RuleId
lazy from checks.base.guidance import Guided
lazy from checks.base.items import FindingItem
lazy from checks.base.modules import ModuleName
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import PYTHON_RULES

NO_PATHS: Final = FrozenList[PurePosixPath]()


@final
@record
class Rule:
    code: str
    advice: str


@final
@record
class Finding:
    line: int
    column: int
    code: str
    message: str
    scope: RuleId | ModuleName | ItemName | None = None
    item: FindingItem

    def key(self) -> ExceptionKey:
        scope = self.scope
        written = (
            scope.dotted() if isinstance(scope, ItemName) else str(scope or "")
        )
        return python_finding_key(self.code, scope=written)


def guided_finding(
    node: stmt | expr,
    *,
    rule: RuleId,
    message: str,
    guide: Guided,
) -> Finding:
    return Finding(
        line=node.lineno,
        column=node.col_offset,
        code=RULES,
        message=f"{message}; fix: {guide.note}",
        scope=rule,
        item=UNNAMED,
    )


def code_of(finding: Finding) -> str:
    key = finding.key()
    return finding.code if isinstance(key, str) else key.display()


def rule_of(finding: Finding) -> str:
    key = finding.key()
    return key if isinstance(key, str) else key.written()


def describe(path: PurePosixPath, *, finding: Finding) -> str:
    location = f"{path}:{finding.line}:{finding.column + 1}"
    return f"{location}: {code_of(finding)} {finding.message}"


def excepted(
    path: PurePosixPath,
    *,
    finding: Finding,
    exceptions: Exceptions,
) -> bool:
    return exceptions.covers(finding.key(), path=path, item=finding.item)


def kept(
    path: PurePosixPath,
    *,
    findings: Iterable[Finding],
    exceptions: Exceptions,
) -> Iterator[Finding]:
    def position(finding: Finding) -> tuple[int, int]:
        return finding.line, finding.column

    yield from (
        finding
        for finding in sorted(findings, key=position)
        if not excepted(path, finding=finding, exceptions=exceptions)
    )


def stale_found(
    family: str,
    *,
    paths: OrderedSequence[PurePosixPath],
    exceptions: Exceptions,
    found: OrderedSequence[checks.base.stale.Finding],
    unchecked: OrderedSequence[PurePosixPath] = NO_PATHS,
) -> FrozenList[Issue]:
    entries = FrozenList.of(
        stale_entries(family, paths=paths, exceptions=exceptions)
    )
    return FrozenList.of(
        stale_exceptions(entries, found=found, unchecked=unchecked)
    )


def stale_entries(
    family: str,
    *,
    paths: OrderedSequence[PurePosixPath],
    exceptions: Exceptions,
) -> Iterator[ExceptionEntry]:
    return (
        entry
        for entry in exceptions.entries
        if PYTHON_RULES.kind(entry.rule) == family
        and any(entry.path.matches(path) for path in paths)
    )


def stale_finding(family: str, *, issue: Issue) -> values.Finding:
    return values.Finding(
        rule=family,
        message=issue_line(issue),
        path=EXCEPTIONS,
    )


def concluded(
    family: str,
    *,
    found: OrderedSequence[tuple[PurePosixPath, Finding]],
    stale: OrderedSequence[Issue],
) -> Outcome:
    outcome = summarized(
        FrozenList(
            *(describe(path, finding=finding) for path, finding in found),
            *map(issue_line, stale),
        ),
    )
    return amend(
        outcome,
        to(
            Outcome,
            findings=FrozenList(
                *(
                    values.Finding(
                        rule=rule_of(finding),
                        message=finding.message,
                        path=path,
                        line=finding.line,
                    )
                    for path, finding in found
                ),
                *(stale_finding(family, issue=issue) for issue in stale),
            ),
        ),
    )


def for_rules(
    exceptions: Exceptions,
    *,
    rules: OrderedSet[RuleId],
) -> Exceptions:
    entries = FrozenList.of(
        entry for entry in exceptions.entries if entry.rule in rules
    )
    return amend(exceptions, to(Exceptions, entries=entries))


def completed(
    family: str,
    *,
    found: OrderedMapping[PurePosixPath, FrozenList[Finding]],
    exceptions: Exceptions,
) -> Outcome:
    evidence = FrozenList.of(
        checks.base.stale.Finding(
            path=path,
            rule=finding.key(),
            item=finding.item,
        )
        for path, findings in found.items()
        for finding in findings
    )
    stale = stale_found(
        family,
        paths=FrozenList.of(found),
        exceptions=exceptions,
        found=evidence,
    )
    return concluded(
        family,
        found=FrozenList.of(
            (path, finding)
            for path, findings in found.items()
            for finding in kept(path, findings=findings, exceptions=exceptions)
        ),
        stale=stale,
    )


def parameters(arguments: ast.arguments) -> FrozenList[arg]:
    return FrozenList(
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *filter(None, (arguments.vararg, arguments.kwarg)),
    )


@catching(SyntaxError)
def parsed_expression(text: str) -> Expression:
    return parse(text, mode="eval")


def unquoted(text: str) -> Iterator[expr]:
    match parsed_expression(text):
        case Ok(parsed):
            yield parsed.body
        case _:
            return


def dictionary_items(node: Dict) -> Iterator[tuple[expr, expr]]:
    fields = iter(node.values)
    for key in node.keys:
        value = next(fields)
        if key is not None:
            yield key, value


def dotted(node: AST) -> str | None:
    match node:
        case Attribute(value=value, attr=attribute):
            base = dotted(value)
            return f"{base}.{attribute}" if base is not None else None
        case _:
            return node.id if isinstance(node, Name) else None


def name_of(node: AST) -> str | None:
    match node:
        case Name(id=name) | Attribute(attr=name):
            return name
        case _:
            return name_of(node.func) if isinstance(node, Call) else None
