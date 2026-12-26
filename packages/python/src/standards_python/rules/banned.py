from ast import parse
from dataclasses import replace
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, final
lazy from ast import AST, Module
lazy from collections.abc import Iterable, Iterator

from checks.base import ast_grep, stale
from checks.base.exceptions import RULES, Exceptions, RuleId
from checks.base.modules import ModuleName
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record
lazy from checks.base.guidance import Guided
lazy from checks.base.values import Outcome
lazy from std.collections import OrderedSet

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
    io_judge,
    judge_acquisition,
    judge_boundary,
    judge_collaborator,
    judge_runtime,
    scanned_file,
)
from standards_python.rules.module_reach import module_findings, package_of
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
    tree: Module,
    *,
    path: PurePosixPath,
    scope: RuleScope,
) -> FrozenList[Finding]:
    judge = resource_judge(
        tree,
        layer=ResourceLayer.SHELL
        if path in scope.shell
        else ResourceLayer.CORE,
        path=path,
        policy=scope,
    )
    found = scanned_file(
        tree, path=path, role=scope.role, judge=judge, provided=scope.provided
    )

    def after_direct_io(issue: Finding) -> bool:
        return issue.scope != DIRECT_IO

    return FrozenList(sorted(found, key=after_direct_io))


class ResourceLayer(Enum):
    SHELL = auto()
    CORE = auto()


def resource_judge(
    tree: Module,
    *,
    layer: ResourceLayer,
    path: PurePosixPath,
    policy: RuleScope,
) -> Judge:
    role = policy.role
    io = io_judge(tree) if role != "runtime" else None
    implementation = role == "runtime" and path == PurePosixPath(
        "src/std/runtime.py"
    )

    def judge(node: AST, scope: Scope) -> Iterator[Finding]:
        if io is not None:
            yield from io(node, scope)
        yield from judge_acquisition(node, scope, role=role)
        if role != "runtime":
            yield from thread_dispatch.judge(node, scope, guide=policy.dispatch)
        if not implementation:
            yield from judge_runtime(node, scope, role=role)
        if layer is ResourceLayer.SHELL:
            yield from judge_collaborator(node, scope)

    return judge


def testing_findings(
    tree: Module,
    *,
    path: PurePosixPath,
    policy: RuleScope,
) -> Iterator[Finding]:
    yield from deterministic_tests.findings(tree, path=path)
    if policy.role == "runtime":
        return

    def judge(node: AST, scope: Scope) -> Iterator[Finding]:
        yield from thread_dispatch.judge(node, scope, guide=policy.dispatch)
        yield from judge_boundary(node, scope)

    yield from scanned_file(tree, path=path, judge=judge)


@final
@record
class FileFindings:
    imports: FrozenList[Finding]
    sources: FrozenList[Finding] = FrozenList[Finding]()
    tests: FrozenList[Finding] = FrozenList[Finding]()

    def visible_imports(self, *, role: ProjectRole | None) -> Iterator[Finding]:
        dispatches = FrozenOrderedSet(
            (issue.line, issue.column)
            for issue in (*self.sources, *self.tests)
            if issue.scope == THREAD_DISPATCH
        )
        for issue in self.imports:
            if role == "runtime" and issue.scope == NO_COLLECTIONS_MODULE:
                continue
            site = issue.line, issue.column
            if issue.scope != IMPORT_THE_NAME or site not in dispatches:
                yield issue


def checked_file(
    path: PurePosixPath,
    *,
    text: str,
    scope: RuleScope,
    owned: OrderedSet[str],
) -> FileFindings:
    tree = parse(text, filename=path.as_posix())
    imports = FrozenList(module_findings(tree, owned=owned))
    match PYTHON_CODE.side(path):
        case "sources":
            return FileFindings(
                imports=imports,
                sources=io_findings(tree, path=path, scope=scope),
            )
        case "tests":
            tests = testing_findings(tree, path=path, policy=scope)
            return FileFindings(imports=imports, tests=FrozenList(tests))
        case _:
            return FileFindings(imports=imports)


def boundary_findings(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    scope: RuleScope,
    standard: Iterable[str],
) -> Iterator[tuple[PurePosixPath, Finding]]:
    owned = FrozenOrderedSet((*standard, *map(package_of, sources)))
    files = FrozenOrderedDict(
        (path, checked_file(path, text=text, scope=scope, owned=owned))
        for path, text in sources.items()
    )
    yield from (
        (path, issue)
        for path, file in files.items()
        for issue in file.visible_imports(role=scope.role)
    )
    yield from (
        (path, issue) for path, file in files.items() for issue in file.sources
    )
    yield from (
        (path, issue) for path, file in files.items() for issue in file.tests
    )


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
