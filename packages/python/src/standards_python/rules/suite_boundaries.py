from ast import (
    AST,
    AsyncFunctionDef,
    Attribute,
    Call,
    Constant,
    Expr,
    FunctionDef,
    Import,
    ImportFrom,
    Name,
    Store,
    stmt,
    unparse,
    walk,
)
from fnmatch import fnmatchcase
from functools import partial
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.ast_grep import Match
from checks.base.exceptions import RULES, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module, source
from checks.base.items import UNNAMED, item_at
from checks.plan.end_to_end import STARTS_OWN_PROGRAM, EndToEndSuite, started
from librarian.core.fixtures import (
    FixtureRequest,
    FixtureSites,
    fixture_edges,
    fixture_sites,
)
from librarian.core.grouping import group
from librarian.core.imports import (
    Anchor,
    ImportedPath,
    ModuleLayout,
    UsedBy,
    imported_paths,
    module_layout,
    search_roots,
)
from librarian.core.languages import parser_for
from librarian.core.names import references
from librarian.core.selection import conftests
from librarian.core.symbols import TOPLEVEL, SymbolId, parsed_source
from librarian.core.tree import (
    FileTree,
    RepoPath,
    Role,
    classify,
    file_tree,
    parse_path,
)
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Ok

from standards_python.rules.catalog import SHELL_BOUNDARY
from standards_python.rules.data_index import (
    assignments,
    lexical_nodes,
    reference,
)
from standards_python.rules.direct_io import Scope, scan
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
CONFTEST: Final = "conftest.py"
PROCESS_APIS: Final = FrozenOrderedSet((
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.getoutput",
    "subprocess.getstatusoutput",
    "asyncio.create_subprocess_exec",
    "asyncio.create_subprocess_shell",
    "asyncio.subprocess.create_subprocess_exec",
    "asyncio.subprocess.create_subprocess_shell",
    "os.system",
    "os.popen",
    "shutil.which",
))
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
    nodes = FrozenList(lexical_nodes(node))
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
                pytester=FrozenOrderedSet(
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
    found = FrozenList(existing)
    sites = FrozenOrderedSet(
        (match.path, match.line, match.column)
        for match in found
        if match.rule == STARTS_OWN_PROGRAM
    )
    return FrozenList((
        *found,
        *(
            match
            for path, text in test_sources(sources)
            for match in process_calls(path, text=text)
            if (match.path, match.line, match.column) not in sites
        ),
    ))


def test_sources(
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[tuple[RepoPath, str]]:
    for file, text in sources.items():
        match parse_path(file.as_posix()):
            case RepoPath() as path if classify(path).role == Role.TEST:
                yield path, text
            case _:
                pass


@final
@record
class TestModule:
    path: RepoPath
    imports: FrozenList[ImportedPath]
    fixtures: FixtureSites
    calls: FrozenOrderedDict[SymbolId, FrozenOrderedSet[str]]
    symbols: FrozenOrderedSet[SymbolId]

    def top(self) -> SymbolId:
        return SymbolId(path=self.path, qualname=TOPLEVEL)


def test_module(path: RepoPath, *, text: str) -> TestModule | None:
    if classify(path).role != Role.TEST:
        return None
    parsed = parsed_source(
        path, source=fixture_source(path, text=text), parsers=parser_for
    )
    if parsed is None:
        return None
    sites = fixture_sites(parsed)
    return TestModule(
        path=path,
        imports=FrozenList(imported_paths(parsed)),
        fixtures=sites,
        calls=FrozenOrderedDict.of(references(parsed)),
        symbols=FrozenOrderedSet(parsed.symbols),
    )


def fixture_source(path: RepoPath, *, text: str) -> bytes:
    match parsed_module(text, filename=str(path)):
        case Ok(tree):
            return "\n".join(map(indexed_statement, tree.body)).encode()
        case _:
            return text.encode()


def indexed_statement(node: stmt) -> str:
    match node:
        case ImportFrom(module=module, level=level, names=aliases):
            origin = "." * level + (module or "")
            return "\n".join(
                f"from {origin} import {unparse(alias)}" for alias in aliases
            )
        case Import():
            return unparse(node).removeprefix("lazy ")
        case _:
            return unparse(node)


def import_targets(
    imported: ImportedPath,
    *,
    layout: ModuleLayout,
    roots: OrderedSet[PurePosixPath],
) -> Iterator[RepoPath]:
    if imported.anchor == Anchor.REPO:
        candidates = (
            (imported.target,) if imported.target in layout.files else ()
        )
    else:
        candidates = (
            (root / imported.target).as_posix()
            for root in roots
            if root.as_posix() in layout.found_under.get(imported.target, ())
        )
    for candidate in candidates:
        match parse_path(candidate):
            case RepoPath() as path:
                yield path
            case _:
                pass


def module_imports(
    module: TestModule,
    *,
    layout: ModuleLayout,
    included: OrderedSet[RepoPath],
) -> Iterator[tuple[SymbolId, SymbolId]]:
    directories = search_roots(str(module.path), layout=layout)
    roots = FrozenOrderedSet(map(PurePosixPath, directories))
    for imported in module.imports:
        owners = (
            imported.users.symbols
            if isinstance(imported.users, UsedBy)
            else FrozenOrderedSet((module.top(),))
        )
        yield from (
            (owner, SymbolId(path=target, qualname=TOPLEVEL))
            for target in import_targets(imported, layout=layout, roots=roots)
            if target in included and target != module.path
            for owner in owners
        )


def called_helpers(module: TestModule) -> Iterator[tuple[SymbolId, SymbolId]]:
    named = FrozenOrderedDict(
        (str(symbol.name), symbol)
        for symbol in module.calls
        if len(symbol.qualname.parts) == 1
    )
    return (
        (caller, callee)
        for caller, names in module.calls.items()
        for name in names
        if (callee := named.get(name)) is not None
    )


@final
@record
class BoundaryGraph:
    edges: FrozenOrderedDict[SymbolId, FrozenOrderedSet[SymbolId]]
    shell: FrozenOrderedSet[SymbolId]


def inherited_requests(
    modules: OrderedMapping[RepoPath, TestModule],
    *,
    tree: FileTree,
) -> Iterator[FixtureRequest]:
    return (
        request
        for module in modules.values()
        if is_suite(module.path)
        for request in visible_requests(module, modules=modules, tree=tree)
    )


def visible_requests(
    module: TestModule,
    *,
    modules: OrderedMapping[RepoPath, TestModule],
    tree: FileTree,
) -> Iterator[FixtureRequest]:
    return (
        FixtureRequest(requester=module.top(), name=request.name)
        for setup in enclosing_modules(module.path, modules=modules, tree=tree)
        for request in module_requests(setup)
    )


def module_requests(module: TestModule) -> Iterator[FixtureRequest]:
    top = module.top()
    return (
        request
        for request in module.fixtures.requests
        if request.requester == top
    )


def enclosing_modules(
    path: RepoPath,
    *,
    modules: OrderedMapping[RepoPath, TestModule],
    tree: FileTree,
) -> Iterator[TestModule]:
    return (
        setup
        for config in conftests(classify(path), tree=tree)
        if (setup := modules.get(config)) is not None
    )


def boundary_graph(
    modules: OrderedMapping[RepoPath, TestModule],
    *,
    paths: OrderedSequence[RepoPath],
    shell: OrderedSet[RepoPath],
) -> BoundaryGraph:
    layout = module_layout(map(str, paths))
    included = FrozenOrderedSet((*modules, *shell))
    tree = file_tree(paths)
    fixtures = fixture_edges(
        FrozenList((
            *(
                request
                for module in modules.values()
                for request in module.fixtures.requests
            ),
            *inherited_requests(modules, tree=tree),
        )),
        fixtures=FrozenList(
            fixture
            for module in modules.values()
            for fixture in module.fixtures.fixtures
        ),
        tree=tree,
    )
    return BoundaryGraph(
        shell=FrozenOrderedSet(
            SymbolId(path=path, qualname=TOPLEVEL) for path in shell
        ),
        edges=FrozenOrderedDict.of(
            group((
                *((edge.src, edge.dst) for edge in fixtures),
                *(
                    edge
                    for module in modules.values()
                    for edge in called_helpers(module)
                ),
                *(
                    edge
                    for module in modules.values()
                    for edge in module_imports(
                        module, layout=layout, included=included
                    )
                ),
                *(
                    (module.top(), symbol)
                    for path, module in modules.items()
                    if path.name != CONFTEST
                    for symbol in module.symbols
                    if symbol != module.top()
                ),
            ))
        ),
    )


type Routes = FrozenOrderedDict[SymbolId, FrozenList[SymbolId]]


def expand_routes(
    frontier: Routes,
    *,
    seen: Routes,
    graph: BoundaryGraph,
) -> Routes:
    following = FrozenOrderedDict(
        (target, FrozenList((*route, target)))
        for node, route in reversed(frontier.items())
        for target in graph.edges.get(node, ())
        if target not in seen
    )
    return (
        expand_routes(following, seen=seen | following, graph=graph)
        if following
        else seen
    )


def shell_findings(
    module: TestModule,
    *,
    graph: BoundaryGraph,
) -> Iterator[Finding]:
    top = module.top()
    roots = FrozenOrderedDict(((top, FrozenList((top,))),))
    reached = expand_routes(roots, seen=roots, graph=graph)
    shell = FrozenList(
        route
        for target, route in reached.items()
        if target != top and target in graph.shell
    )
    for route in shell[1:]:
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


def is_suite(path: RepoPath) -> bool:
    return fnmatchcase(str(path.name), "test_*.py") or fnmatchcase(
        str(path.name), "*_test.py"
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
    indexed = FrozenOrderedDict(
        (path, text) for path, text in paths if isinstance(path, RepoPath)
    )
    modules = FrozenOrderedDict(
        (path, module)
        for path, text in indexed.items()
        if (module := test_module(path, text=text)) is not None
    )
    graph = boundary_graph(
        modules,
        paths=FrozenList(indexed),
        shell=FrozenOrderedSet(
            path
            for path, text in indexed.items()
            if PurePosixPath(str(path)) in shell
            and has_module_code(path, text=text)
        ),
    )
    yield from (
        (file, finding)
        for path, module in modules.items()
        if is_suite(path) and (file := PurePosixPath(str(path))) not in suites
        for finding in shell_findings(module, graph=graph)
    )


def evaluate(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    shell: OrderedSet[PurePosixPath],
    suites: OrderedSet[PurePosixPath] = NO_SUITES,
) -> FrozenList[tuple[PurePosixPath, Finding]]:
    processes = started(
        process_matches(sources, existing=()),
        suites=FrozenList(EndToEndSuite(path=path) for path in suites),
    )
    return FrozenList((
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
    ))
