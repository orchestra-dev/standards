from dataclasses import replace
from enum import Enum
from functools import partial
from pathlib import Path
from typing import Final, assert_never, final
lazy from collections.abc import Callable
lazy from pathlib import PurePosixPath

import checks
import std
import tree_sitter
import tree_sitter_css
import tree_sitter_html
import tree_sitter_typescript
from checks.base.comments import ParseStatus
from checks.base.git_index import tracked
from checks.languages.judging import decoded_text, end_to_end_at, exceptions_at
from checks.plan.selection import check_name
from checks.runtime.keying import tracked_snapshot
from librarian.shell.interfaces.verification import (
    PythonScanCompletion,
    PythonScanPolicy,
    python_clean_plan,
)
from librarian.shell.python_symbols import MissingTypeStubsError
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Steps, catching, collected, do
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome
lazy from checks.plan.declaration import Context
lazy from librarian.core.verification import LocalBinding
lazy from librarian.shell.interfaces.verification import PythonCleanPlan
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import (
    api_query,
    declared_exceptions,
    project_role,
    pyproject_loaded,
    stub_overlay,
)
from standards_python.rules import bool_rules, purity, std_api, symbol_rules
from standards_python.rules.catalog import BOOLEAN_RULE_IDS
from standards_python.rules.scans import FileScan, Reused, Scan, Selection
from standards_python.rules.source import for_rules
lazy from standards_python.rules.pyproject import ProjectRole
lazy from standards_python.rules.type_applications import IndexSymbols

IMPLEMENTATIONS: Final = FrozenList((
    Path(__file__).parent.parent,
    Path(checks.__file__).parent,
    Path(std.__file__).parent,
))
SYMBOL_IMPLEMENTATIONS: Final = FrozenList((
    *IMPLEMENTATIONS,
    Path(tree_sitter.__file__).parent,
    Path(tree_sitter_css.__file__).parent,
    Path(tree_sitter_html.__file__).parent,
    Path(tree_sitter_typescript.__file__).parent,
))


class Family(Enum):
    BOOLEAN = "bool-rules"
    SYMBOL = "symbol-rules"


@final
@record
class Policy:
    roles: FrozenOrderedDict[PurePosixPath, str]
    exceptions: Exceptions
    symbols: symbol_rules.Policy | None = None
    role: ProjectRole | None = None
    problems: FrozenList[str] = FrozenList()

    def fingerprint(self, toolchain: str) -> str:
        skipped = FrozenList(sorted(self.exceptions.skipped))
        decorators = (
            self.symbols.decorators if self.symbols is not None else None
        )
        return repr((toolchain, skipped, decorators, self.role))


@do
def policy_of(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    family: Family,
) -> Steps[Policy, Malformed]:
    manifest = yield from pyproject_loaded(context.project)
    shell = FrozenOrderedSet(purity.shell_paths(manifest, paths=files))
    roles = FrozenOrderedDict[PurePosixPath, str](
        (path, "shell" if path in shell else "ordinary")
        for path in FrozenOrderedSet(files)
    )
    if family is Family.BOOLEAN:
        declared = yield from declared_exceptions(context)
        return Policy(roles=roles, exceptions=declared)
    exceptions = yield from exceptions_at(context.project)
    suites = yield from end_to_end_at(context)
    if suites.problems:
        return Policy(
            roles=roles, exceptions=exceptions, problems=suites.problems
        )
    role = yield from project_role(context, part=manifest)
    return Policy(
        roles=roles,
        exceptions=exceptions,
        role=role,
        symbols=symbol_rules.Policy(
            decorators=manifest.tools.record_decorators,
            shell=shell,
            suites=FrozenOrderedSet(item.path for item in suites.suites),
        ),
    )


def plan_of(
    context: Context,
    *,
    policy: Policy,
    toolchain: str,
) -> PythonCleanPlan:
    family = Family.SYMBOL if policy.symbols is not None else Family.BOOLEAN
    name = check_name("python", check=family.value)
    local = context.local
    scan_policy = PythonScanPolicy(
        key=policy.fingerprint(toolchain),
        implementations=SYMBOL_IMPLEMENTATIONS
        if policy.symbols is not None
        else IMPLEMENTATIONS,
        query=api_query(
            context, role=policy.role, requested=std_api.SYMBOL_APIS
        )
        if policy.symbols is not None
        else None,
    )
    return python_clean_plan(
        context.project.absolute(),
        files=policy.roles,
        policy=scan_policy,
        local=local if local == name else None,
    )


def failed_read(error: OSError) -> Malformed:
    return Malformed(message=str(error))


@do
def read_source(
    path: PurePosixPath,
    *,
    plan: PythonCleanPlan,
) -> Steps[tuple[PurePosixPath, str], Malformed]:
    data = yield from plan.read_file(path).failing_as(failed_read)
    text = yield from decoded_text(data, path=path)
    return path, text


def stable(context: Context) -> bool:
    match context.snapshot:
        case Ok(snapshot):
            return tracked_snapshot(context.project) == Ok(tracked(snapshot))
        case _:
            return False


@do
def inspect_sources(
    root: Path,
    *,
    plan: PythonCleanPlan,
    policy: Policy,
) -> Steps[Scan, Malformed]:
    def index_of(path: PurePosixPath) -> IndexSymbols:
        return partial(plan.reader(path).symbols, overlay=stub_overlay)

    def require_source(path: PurePosixPath, *, source: PurePosixPath) -> None:
        plan.reader(path).require_source(source)

    selection = Selection(
        index=index_of,
        require_source=require_source,
        reasons=FrozenOrderedDict(
            (path, decision.reason) for path, decision in plan.decisions.items()
        ),
        reusable=FrozenOrderedSet(
            path for path, decision in plan.decisions.items() if decision.reuse
        ),
    )
    entries = yield from collected(
        read_source(path, plan=plan)
        for path in policy.roles
        if policy.symbols is not None or path not in selection.reusable
    )
    sources = FrozenOrderedDict(entries)
    if policy.symbols is not None:
        return symbol_rules.run(
            root,
            sources=sources,
            exceptions=policy.exceptions,
            selection=selection,
            policy=replace(policy.symbols, provided=plan.provided),
        )

    def inspect(path: PurePosixPath, *, index: IndexSymbols) -> FileScan:
        match sources.get(path):
            case None:
                message = f"Missing scan input for {path}"
                raise ValueError(message)
            case text:
                pass
        return bool_rules.file_findings(
            root,
            path=path,
            text=text,
            index=index,
            excluded=FrozenOrderedSet((bool_rules.RecordForm.TYPED_DICT,))
            if policy.roles.get(path) == "shell"
            else bool_rules.NO_EXCLUSIONS,
        )

    return selection.scan(
        FrozenList(policy.roles),
        inspect=inspect,
        exceptions=for_rules(policy.exceptions, rules=BOOLEAN_RULE_IDS),
    )


def report(scan: Scan, *, plan: PythonCleanPlan) -> None:
    for path, found in scan.files.items():
        match found:
            case Reused():
                continue
            case FileScan():
                plan.report(
                    path,
                    completion=PythonScanCompletion.COMPLETE
                    if found.parse_status is ParseStatus.COMPLETE
                    else PythonScanCompletion.INCOMPLETE,
                    findings=len(found.findings),
                )
            case _:
                assert_never(found)


@do
def judge(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    toolchain: str,
    family: Family,
) -> Steps[Scan, Malformed]:
    policy = yield from policy_of(context, files=files, family=family)
    if policy.problems:
        return Scan(
            files=FrozenOrderedDict(),
            reasons=FrozenOrderedDict(),
            exceptions=policy.exceptions,
            problems=policy.problems,
        )
    plan = plan_of(context, policy=policy, toolchain=toolchain)
    found = yield from inspect_sources(
        context.project.absolute(), plan=plan, policy=policy
    )
    if context.local is None:
        return found
    report(found, plan=plan)
    if (
        not stable(context)
        or policy_of(context, files=files, family=family) != Ok(policy)
        or not plan.finish()
    ):
        failure = yield from Err(
            Malformed(
                message=f"{family.value} inputs changed during execution. Verify the current checkout."
            )
        )
        return failure
    return replace(found, local=plan.binding)


def result(scan: Scan, *, context: Context) -> Outcome:
    outcome = scan.outcome()
    if context.local is None or scan.problems:
        return outcome
    visited = sum(isinstance(item, FileScan) for item in scan.files.values())
    reused = len(scan.files) - visited
    summary = f"Scanned {visited} files, reused {reused} verified clean files"
    return replace(
        outcome, local=scan.local, lines=FrozenList((summary, *outcome.lines))
    )


def validate(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    family: Family,
    toolchain: Callable[[Context], str],
) -> LocalBinding | None:
    @catching(MissingTypeStubsError, OSError)
    def binding() -> LocalBinding | None:
        match policy_of(context, files=files, family=family):
            case Ok(policy) if not policy.problems:
                return plan_of(
                    context, policy=policy, toolchain=toolchain(context)
                ).binding
            case _:
                return None

    match binding():
        case Ok(proof):
            return proof
        case _:
            return None
