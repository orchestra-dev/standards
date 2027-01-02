from ast import (
    AST,
    AsyncFunctionDef,
    Attribute,
    Call,
    Constant,
    Expr,
    FunctionDef,
    Name,
    Store,
    walk,
)
from functools import partial
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.ast_grep import Match
from checks.base.exceptions import RULES, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module, source
from checks.base.items import UNNAMED, item_at
from checks.plan.end_to_end import STARTS_OWN_PROGRAM, EndToEndSuite, started
from librarian.core.python_tests import SuiteReach, suite_reach
from librarian.core.symbols import TOPLEVEL
from librarian.core.tree import RepoPath, Role, classify, parse_path
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.result import Ok

from standards_python.rules.catalog import SHELL_BOUNDARY
from standards_python.rules.data_index import (
    assignments,
    lexical_nodes,
    reference,
)
from standards_python.rules.direct_io import COMMAND_APIS, Scope, scan
from standards_python.rules.source import Finding

NO_SUITES: Final = FrozenOrderedSet[PurePosixPath]()
GUIDANCE: Final = FrozenOrderedDict.of({
    SHELL_BOUNDARY: Guided(
        note=(
            "test one shell module per file. Fake collaborators reached through"
            " test helpers or pytest fixtures, or use a versioned recording."
            " The check follows static fixture requests, including autouse and"
            " usefixtures. It skips dynamic getfixturevalue calls and plugin discovery"
        ),
        topic=Topic.TESTS,
    ),
})
PROCESS_APIS: Final = FrozenOrderedSet(*COMMAND_APIS, "shutil.which")
OS_PROCESS_PREFIXES: Final = (
    "os.spawn",
    "os.posix_spawn",
    "os.fork",
    "os.exec",
)


def pytester_calls(node: FunctionDef | AsyncFunctionDef) -> Iterator[Call]:
    if not node.name.startswith("test") or not any(
        parameter.arg == "pytester"
        for parameter in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        )
    ):
        return
    nodes = FrozenList.of(lexical_nodes(node))
    if any(
        (
            isinstance(child, Name)
            and child.id == "pytester"
            and isinstance(child.ctx, Store)
        )
        or any(
            name == "pytester"
            for name, _ in assignments(child, bindings=FrozenOrderedDict())
        )
        for child in nodes
    ):
        return
    for child in nodes:
        match child:
            case Call(
                func=Attribute(
                    value=Name(id="pytester"), attr="runpytest_subprocess"
                )
            ):
                yield child
            case _:
                pass


def process_api(
    node: Call,
    *,
    scope: Scope,
    pytester: OrderedSet[Call],
) -> str | None:
    name = reference(node.func, bindings=scope.bindings)
    if name in PROCESS_APIS or name.startswith(OS_PROCESS_PREFIXES):
        return name
    return "pytester.runpytest_subprocess" if node in pytester else None


def judge_process(
    node: AST,
    scope: Scope,
    *,
    pytester: OrderedSet[Call],
) -> Iterator[Finding]:
    match node:
        case Call() if api := process_api(node, scope=scope, pytester=pytester):
            yield Finding(
                line=node.lineno,
                column=node.col_offset,
                code=RULES,
                scope=RuleId(STARTS_OWN_PROGRAM),
                item=item_at(scope.names),
                message=(
                    f"`{api}` leaves the test process; fix: test the adapter against"
                    " a recorded output of the tool, kept as a fixture and refreshed"
                    " by a tool in `tools/`"
                ),
            )
        case _:
            pass


def process_calls(path: RepoPath, *, text: str) -> Iterator[Match]:
    file = PurePosixPath(str(path))
    match parsed_module(text, filename=str(path)):
        case Ok(tree):
            judge = partial(
                judge_process,
                pytester=FrozenOrderedSet.of(
                    call
                    for node in walk(tree)
                    if isinstance(node, FunctionDef | AsyncFunctionDef)
                    for call in pytester_calls(node)
                ),
            )
            found = scan(
                tree,
                scope=Scope(
                    bindings=FrozenOrderedDict(),
                    names=source(file).module.parts,
                    judge=judge,
                ),
            )
            yield from (
                Match(
                    path=file,
                    line=each.line,
                    column=each.column,
                    rule=STARTS_OWN_PROGRAM,
                    message=each.message,
                    item=each.item,
                )
                for each in found
            )
        case _:
            return


def process_matches(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    existing: Iterable[Match],
) -> FrozenList[Match]:
    found = FrozenList.of(existing)
    sites = FrozenOrderedSet.of(
        (match.path, match.line, match.column)
        for match in found
        if match.rule == STARTS_OWN_PROGRAM
    )
    return FrozenList(
        *found,
        *(
            match
            for path, text in test_sources(sources)
            for match in process_calls(path, text=text)
            if (match.path, match.line, match.column) not in sites
        ),
    )


def test_sources(
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[tuple[RepoPath, str]]:
    for file, text in sources.items():
        match parse_path(file.as_posix()):
            case RepoPath() as path if classify(path).role == Role.TEST:
                yield path, text
            case _:
                pass


def shell_findings(reach: SuiteReach) -> Iterator[Finding]:
    for route in reach.routes[1:]:
        via = " -> ".join(
            str(node).removesuffix(f"::{TOPLEVEL}") for node in route
        )
        yield Finding(
            line=1,
            column=0,
            code=RULES,
            scope=SHELL_BOUNDARY,
            item=UNNAMED,
            message=f"the test reaches an additional shell module along {via}; fix: fake the collaborator",
        )


def has_module_code(path: RepoPath, *, text: str) -> bool:
    return path.name != "__init__.py" or has_initializer_code(path, text=text)


def has_initializer_code(path: RepoPath, *, text: str) -> bool:
    match parsed_module(text, filename=str(path)):
        case Ok(tree):
            return any(
                not isinstance(node, Expr)
                or not isinstance(node.value, Constant)
                for node in tree.body
            )
        case _:
            return True


def shell_violations(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    shell: OrderedSet[PurePosixPath],
    suites: OrderedSet[PurePosixPath] = NO_SUITES,
) -> Iterator[tuple[PurePosixPath, Finding]]:
    if not shell:
        return
    paths = (
        (parse_path(file.as_posix()), text)
        for file, text in sorted(sources.items())
    )
    indexed = FrozenOrderedDict.of_pairs(
        (path, text) for path, text in paths if isinstance(path, RepoPath)
    )
    reached = suite_reach(
        indexed,
        excluded=FrozenOrderedSet.of(
            path for path in indexed if PurePosixPath(str(path)) in suites
        ),
        targets=FrozenOrderedSet.of(
            path
            for path, text in indexed.items()
            if PurePosixPath(str(path)) in shell
            and has_module_code(path, text=text)
        ),
    )
    yield from (
        (PurePosixPath(str(reach.suite)), finding)
        for reach in reached
        for finding in shell_findings(reach)
    )


def evaluate(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    shell: OrderedSet[PurePosixPath],
    suites: OrderedSet[PurePosixPath] = NO_SUITES,
) -> FrozenList[tuple[PurePosixPath, Finding]]:
    processes = started(
        process_matches(sources, existing=()),
        suites=FrozenList.of(EndToEndSuite(path=path) for path in suites),
    )
    return FrozenList(
        *(
            (
                found.path,
                Finding(
                    line=found.line,
                    column=found.column,
                    code=RULES,
                    scope=RuleId(found.rule),
                    item=found.item,
                    message=found.message,
                ),
            )
            for found in processes
        ),
        *shell_violations(sources, shell=shell, suites=suites),
    )
