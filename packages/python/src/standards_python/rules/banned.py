from dataclasses import replace
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, final
lazy from ast import AST
lazy from collections.abc import Iterable, Iterator

from checks.base import ast_grep, stale
from checks.base.exceptions import RULES, Exceptions, RuleId
from checks.base.modules import ModuleName
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record
lazy from checks.base.guidance import Guided
lazy from checks.base.values import Outcome

from standards_python.rules import (
    deterministic_tests,
    hook_bases,
    runtime_mechanisms,
    std_api,
    thread_dispatch,
    vendor_literals,
)
from standards_python.rules.catalog import (
    DIRECT_IO,
    IMPORT_THE_NAME,
    NO_COLLECTIONS_MODULE,
    NO_TRY_EXCEPT,
    PYTHON_CODE,
    SYMBOL_RULE_IDS,
    THREAD_DISPATCH,
)
from standards_python.rules.direct_io import (
    Scope,
    file_findings,
    judge_acquisition,
    judge_boundary,
    judge_collaborator,
    judge_runtime,
    scanned_file,
)
from standards_python.rules.module_reach import import_findings
from standards_python.rules.source import (
    Finding,
    concluded,
    excepted,
    stale_found,
)
lazy from standards_python.rules.direct_io import Judge
lazy from standards_python.rules.pyproject import ProjectRole


@final
@record
class RuleScope:
    role: ProjectRole | None = None
    shell: FrozenOrderedSet[PurePosixPath] = FrozenOrderedSet[PurePosixPath]()
    unchecked: FrozenList[PurePosixPath] = FrozenList[PurePosixPath]()
    interfaces: FrozenList[ModuleName] = FrozenList[ModuleName]()
    provided: FrozenOrderedSet[str] = std_api.MISSING

    @property
    def dispatch(self) -> Guided:
        return (
            thread_dispatch.SUPPORTED
            if std_api.BLOCKING in self.provided
            else thread_dispatch.ADAPTER
        )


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


def io_findings(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    scope: RuleScope,
) -> Iterator[tuple[PurePosixPath, Finding]]:
    for path, text in sources.items():
        if PYTHON_CODE.side(path) != "sources":
            continue
        if scope.role != "runtime":
            yield from (
                (path, found)
                for found in file_findings(
                    text, path=path, provided=scope.provided
                )
            )
        yield from (
            (path, found)
            for found in scanned_file(
                text,
                path=path,
                role=scope.role,
                judge=resource_judge(
                    layer=ResourceLayer.SHELL
                    if path in scope.shell
                    else ResourceLayer.CORE,
                    path=path,
                    policy=scope,
                ),
            )
        )


class ResourceLayer(Enum):
    SHELL = auto()
    CORE = auto()


def resource_judge(
    *,
    layer: ResourceLayer,
    path: PurePosixPath,
    policy: RuleScope,
) -> Judge:
    role = policy.role
    implementation = role == "runtime" and path == PurePosixPath(
        "src/std/runtime.py"
    )

    def judge(node: AST, scope: Scope) -> Iterator[Finding]:
        yield from judge_acquisition(node, scope, role=role)
        if role != "runtime":
            yield from thread_dispatch.judge(node, scope, guide=policy.dispatch)
        if not implementation:
            yield from judge_runtime(node, scope, role=role)
        if layer is ResourceLayer.SHELL:
            yield from judge_collaborator(node, scope)

    return judge


def testing_findings(
    text: str,
    *,
    path: PurePosixPath,
    policy: RuleScope,
) -> Iterator[Finding]:
    yield from deterministic_tests.file_findings(text, path=path)
    if policy.role == "runtime":
        return

    def judge(node: AST, scope: Scope) -> Iterator[Finding]:
        yield from thread_dispatch.judge(node, scope, guide=policy.dispatch)
        yield from judge_boundary(node, scope)

    yield from scanned_file(text, path=path, judge=judge)


def boundary_findings(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    scope: RuleScope,
    standard: Iterable[str],
) -> Iterator[tuple[PurePosixPath, Finding]]:
    boundaries = FrozenList((
        *io_findings(sources, scope=scope),
        *(
            (path, finding)
            for path, text in sources.items()
            if PYTHON_CODE.side(path) == "tests"
            for finding in testing_findings(text, path=path, policy=scope)
        ),
    ))
    dispatches = FrozenOrderedSet(
        (path, judged.line, judged.column)
        for path, judged in boundaries
        if judged.scope == THREAD_DISPATCH
    )
    for path, judged in import_findings(sources, standard=standard):
        if scope.role == "runtime" and judged.scope == NO_COLLECTIONS_MODULE:
            continue
        site = path, judged.line, judged.column
        if judged.scope != IMPORT_THE_NAME or site not in dispatches:
            yield path, judged
    yield from boundaries


def run(
    matched: OrderedSequence[ast_grep.Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    standard: Iterable[str],
    scope: RuleScope = FULL_PROJECT,
) -> Outcome:
    files = FrozenList(sources)
    reported = (
        runtime_mechanisms.reported(matched, sources=sources)
        if scope.role == "runtime"
        else matched
    )
    hooks = hook_bases.reported(
        FrozenList(reported),
        sources=sources,
        bases=hook_bases.approved((*files, *scope.unchecked), role=scope.role),
    )
    local = hook_bases.from_own_package(FrozenList(hooks), sources=sources)
    found = FrozenList((
        *(
            (match.path, finding(match))
            for match in vendor_literals.reported(local, sources=sources)
            if scope.role != "runtime" or match.rule != NO_TRY_EXCEPT
        ),
        *boundary_findings(sources, scope=scope, standard=standard),
    ))
    evidence = FrozenList(
        stale.Finding(path=path, rule=judged.key(), item=judged.item)
        for path, judged in found
    )
    entries = FrozenList(
        entry
        for entry in exceptions.entries
        if entry.rule not in SYMBOL_RULE_IDS
        and (
            scope.role != "runtime"
            or entry.rule
            not in {
                DIRECT_IO,
                NO_COLLECTIONS_MODULE,
                NO_TRY_EXCEPT,
                THREAD_DISPATCH,
            }
        )
    )
    owned = replace(exceptions, entries=entries)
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
            exceptions=owned,
            found=evidence,
            unchecked=scope.unchecked,
        ),
    )
