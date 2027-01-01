from ast import (
    AST,
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Compare,
    Constant,
    Del,
    DictComp,
    Eq,
    Expr,
    FunctionDef,
    GeneratorExp,
    Global,
    Gt,
    If,
    Import,
    ImportFrom,
    Lambda,
    ListComp,
    Lt,
    Module,
    Name,
    Nonlocal,
    Return,
    SetComp,
    Starred,
    Store,
    Try,
    Tuple,
    With,
    Yield,
    iter_child_nodes,
    keyword,
    walk,
    withitem,
)
from enum import Flag, auto
from functools import partial
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final, final
lazy from ast import expr, stmt
lazy from collections.abc import Callable, Iterator

from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module, source
from checks.base.items import item_at
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.record import amend, stateful, to
from std.result import Ok
lazy from std.collections import OrderedSequence, OrderedSet

from standards_python.rules import (
    command_io,
    file_writes,
    path_operations,
    runtime_inputs,
    std_api,
)
from standards_python.rules.catalog import (
    ACQUIRE_IN_WITH,
    DIRECT_IO,
    EFFECTS_ARE_COLLABORATORS,
    NESTED_EFFECT_RUN,
    RUN_ASYNC_ARGUMENT,
    RUN_TERMINAL,
    STD_CODECS,
)
from standards_python.rules.data_index import (
    PATH_TYPE,
    lexical_nodes,
    path_value,
    pool_value,
    reference,
    scoped_bindings,
)
from standards_python.rules.source import (
    Finding,
    guided_finding,
    parameters,
)
lazy from standards_python.rules.data_index import Bindings
lazy from standards_python.rules.pyproject import ProjectRole

EFFECT: Final = Guided(
    note="move the call into an async `@effect` function",
    topic=Topic.FUNCTIONS,
)
COMPOSE: Final = Guided(
    note=(
        "use `yield from work` in `@std.effect.do` or `await work` inside an async"
        " effect. Return the effect from synchronous helpers. Start the runtime"
        " once at application startup with `work > run`. When an external host"
        " owns the loop and your std version provides it, enter with"
        " `await (work > run_async)` in its callback"
    ),
    topic=Topic.FUNCTIONS,
)
CODECS: Final = Guided(
    note=(
        "declare the input type and use `std.codec.Json(Record)` for JSON"
        " or `std.codec.validated(value, Record)` for Python data. Keep scalar"
        " types exact. Use `std.schema.TextForm` for domain types stored as text."
        " Only std owns Pydantic validation and serialization"
    ),
    topic=Topic.TYPES,
)
TERMINAL: Final = Guided(
    note=(
        "compose the steps with `>>` and finish with `work > run`."
        " Give configuration to the terminal, as in `source >> process > run(core_limit=1)`."
        " In an external async host use `await (work > run_async)`"
    ),
    topic=Topic.FUNCTIONS,
)
SYNC_TERMINAL: Final = "std.runtime.run"
ASYNC_TERMINAL: Final = "std.runtime.run_async"
HOST_ENTRY: Final = Guided(
    note=(
        "when your std pin provides `run_async`, use `await (work > run_async)`"
        " in an external host callback. Configure the terminal with keyword"
        " options, as in `await (work > run_async(core_limit=1))`."
        " Inside a std effect, use `await work`"
    ),
    topic=Topic.FUNCTIONS,
)
SPAWN_GUIDANCE: Final = (
    "use `std.command.command` to wait for completion. For status and bytes use `executed`."
    f" {command_io.GROUP}. Keep a supervisor for PID access, graceful escalation"
    " or external groups and reap its own child with `os.waitpid(pid, 0)`."
    " For a worker that must outlive its caller and append both streams to one log,"
    " use `std.command.detached(argv, log=path)` when your std pin provides it."
    " Success confirms launch only. The host must reap orphans."
    " Check the worker's state before retrying a cancelled launch"
)
ACQUIRE: Final = (
    "acquire it in a `with` that releases it, yield it from a context"
    " manager that closes it, or bind the acquisition and release with"
    " `key.managed(acquire, release)(argument)(work)` from `std.capabilities`"
)
SQLITE: Final = "sqlite3.connect"
DATABASE: Final = (
    "a transaction leaves the connection open. Yield the connection from a"
    " synchronous `@contextmanager` inside `with closing(connect(path)) as connection`."
    " Return `entered(partial(database, path), catching=Error)` from `acquire`"
    " for typed opening errors. Wrap queries with `@catching(Error)` from `std.result`."
    " Bind `db = capability(Database, Connection)`. Use `read_summary = db[acquire](summary)`"
    " in `path >> read_summary >> publish` to close before publication."
    " For one connection per subscription use `during = db.built_by(acquire(path))`"
    " and `during(streamed(ids) >> exists)`. Exhaustion, failure, early stop and"
    " cancellation release it. Keep queries and cleanup on the opening thread."
    " These calls block that thread. If blocking is unacceptable, run the entire"
    " lifetime on one worker. Separate dispatches can switch threads"
)
LIFETIME: Final = Guided(
    note=f"{ACQUIRE}. For a POSIX spawn, {SPAWN_GUIDANCE}. For SQLite, {DATABASE}",
    topic=Topic.CONTROL_FLOW,
)
COLLABORATOR: Final = Guided(
    note=(
        "give the method a collaborator through a field or a capability from"
        " `std.capabilities`, and bind the concrete implementation where the"
        " shell assembles the work"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    ACQUIRE_IN_WITH: LIFETIME,
    DIRECT_IO: amend(
        EFFECT,
        to(
            Guided,
            note=f"for processes, {command_io.GUIDANCE} {file_writes.GUIDANCE} {path_operations.GUIDANCE} For other direct I/O, {EFFECT.note}",
        ),
    ),
    NESTED_EFFECT_RUN: COMPOSE,
    RUN_ASYNC_ARGUMENT: HOST_ENTRY,
    RUN_TERMINAL: TERMINAL,
    STD_CODECS: CODECS,
    EFFECTS_ARE_COLLABORATORS: COLLABORATOR,
})
BUILTINS: Final = FrozenOrderedDict.of({
    "open": "builtins.open",
    "print": "builtins.print",
    "input": "builtins.input",
})
PATH_METHODS: Final = FrozenOrderedSet((
    "chmod",
    "exists",
    "glob",
    "is_dir",
    "is_file",
    "is_symlink",
    "iterdir",
    "lchmod",
    "lstat",
    "mkdir",
    "open",
    "read_bytes",
    "read_text",
    "readlink",
    "rename",
    "replace",
    "resolve",
    "rglob",
    "rmdir",
    "samefile",
    "stat",
    "symlink_to",
    "touch",
    "unlink",
    "walk",
    "write_bytes",
    "write_text",
))
PROCESSES: Final = FrozenOrderedSet((
    "run",
    "call",
    "check_call",
    "check_output",
    "getoutput",
    "getstatusoutput",
    "Popen",
))
ASYNC_COMMANDS: Final = FrozenOrderedSet((
    "asyncio.create_subprocess_exec",
    "asyncio.create_subprocess_shell",
    "asyncio.subprocess.create_subprocess_exec",
    "asyncio.subprocess.create_subprocess_shell",
))
COMMAND_APIS: Final = FrozenOrderedSet((
    "os.popen",
    "os.system",
    *ASYNC_COMMANDS,
    *(f"subprocess.{name}" for name in PROCESSES),
))
SHUTIL: Final = FrozenOrderedSet((
    "chown",
    "copy",
    "copy2",
    "copyfile",
    "copymode",
    "copystat",
    "copytree",
    "disk_usage",
    "make_archive",
    "move",
    "rmtree",
    "unpack_archive",
))
SOCKETS: Final = FrozenOrderedSet((
    "create_connection",
    "create_server",
    "fromfd",
    "getaddrinfo",
    "getfqdn",
    "gethostbyaddr",
    "gethostbyname",
    "gethostbyname_ex",
    "getnameinfo",
    "socket",
    "socketpair",
))
TEMPORARY: Final = FrozenOrderedSet((
    "NamedTemporaryFile",
    "SpooledTemporaryFile",
    "TemporaryDirectory",
    "TemporaryFile",
    "mkdtemp",
    "mkstemp",
))
OS: Final = FrozenOrderedSet((
    "access",
    "chdir",
    "chmod",
    "chown",
    "close",
    "fchmod",
    "fchown",
    "fdopen",
    "fork",
    "fstat",
    "fsync",
    "ftruncate",
    "getcwd",
    "kill",
    "link",
    "listdir",
    "lstat",
    "mkdir",
    "makedirs",
    "open",
    "pread",
    "pwrite",
    "read",
    "readlink",
    "remove",
    "removedirs",
    "rename",
    "renames",
    "replace",
    "rmdir",
    "scandir",
    "startfile",
    "stat",
    "symlink",
    "truncate",
    "unlink",
    "wait",
    "waitpid",
    "walk",
    "write",
    *(
        f"{kind}{suffix}"
        for kind in ("exec", "spawn")
        for suffix in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")
    ),
))
OS_PATH: Final = FrozenOrderedSet((
    "exists",
    "getatime",
    "getctime",
    "getmtime",
    "getsize",
    "isdir",
    "isfile",
    "islink",
    "ismount",
    "lexists",
    "realpath",
    "samefile",
))
APIS: Final = FrozenOrderedSet((
    *BUILTINS.values(),
    *COMMAND_APIS,
    "io.open",
    SQLITE,
    *(
        f"{module}.{operation}"
        for module, operations in (
            (PATH_TYPE, PATH_METHODS),
            ("os", OS),
            ("os.path", OS_PATH),
            ("shutil", SHUTIL),
            ("socket", SOCKETS),
            ("tempfile", TEMPORARY),
        )
        for operation in operations
    ),
))
FILE_LINES: Final = "std.files.file_lines"
ALTERNATIVES: Final = FrozenOrderedDict.of({
    "pathlib.Path.read_bytes": "source >> read(bytes)",
    "pathlib.Path.write_bytes": "data >> write(bytes) >> target",
    "pathlib.Path.write_text": "text >> write(str) >> target",
})


def resolved(node: expr, *, bindings: Bindings) -> str:
    match node:
        case Attribute(value=receiver, attr=name) if path_value(
            receiver, bindings=bindings
        ):
            return f"{PATH_TYPE}.{name}"
        case _:
            return reference(node, bindings=bindings)


METADATA: Final = (
    "return a lazy std.files operation. With pipeline support, use"
    " `path >> file_stat(follow_symlinks=True)` for stat or `path >> file_size`"
    " for its size alone. For lstat, use `path >> file_stat(follow_symlinks=False)`."
    " On earlier pins call `file_stat(path, follow_symlinks=...)`."
    " Preserve the link policy, the original OSError and handling of missing"
    " files. Read multiple fields from one result. Keep descriptor and dir_fd"
    " operations in their own adapter"
)


def advice(api: str) -> str:
    match api:
        case (
            "pathlib.Path.stat" | "pathlib.Path.lstat" | "os.stat" | "os.lstat"
        ):
            return METADATA
        case "tempfile.TemporaryDirectory" | "tempfile.mkdtemp":
            return runtime_inputs.SCRATCH.note
        case _ if api in COMMAND_APIS:
            return command_io.COMMAND
        case _:
            pass
    if api in {
        path_operations.UNLINK,
        path_operations.RESOLVE,
        path_operations.MKDIR,
    }:
        return path_operations.GUIDANCE
    if alternative := ALTERNATIVES.get(api):
        return f"use `{alternative}` or {EFFECT.note}"
    return fallback(api)


def fallback(api: str) -> str:
    match api:
        case _ if api == f"{PATH_TYPE}.read_text":
            return (
                "for UTF-8 use `source >> read(str)` to keep the whole text."
                f" Use `{FILE_LINES}(source)` to stream lines without their"
                " line endings. Handle `OSError` and `Malformed`. Preserve"
                " any custom encoding, newline conversion or error handling"
                " in the adapter"
            )
        case _ if api == SQLITE:
            return DATABASE
        case _:
            return EFFECT.note


def bypass(api: str) -> str:
    match api:
        case _ if api == SQLITE:
            return "`sqlite3.connect` opens a blocking connection outside a closing provider"
        case _ if api in COMMAND_APIS:
            return f"`{api}` bypasses std command execution"
        case _:
            return f"`{api}` does I/O outside an async body"


def diagnostic(
    node: Call,
    *,
    api: str,
    names: OrderedSequence[str],
    note: str,
) -> Finding:
    guidance = amend(EFFECT, to(Guided, note=note))
    found = guided_finding(
        node, rule=DIRECT_IO, message=bypass(api), guide=guidance
    )
    return amend(found, to(Finding, item=item_at(names)))


type Judge = Callable[[AST, Scope], Iterator[Finding]]


class Execution(Flag):
    SYNC = 0
    ASYNC = auto()
    STD = auto()


def std_effect(node: expr, *, bindings: Bindings) -> bool:
    match node:
        case Call(func=decorator):
            return reference(decorator, bindings=bindings) in {
                "std.effect.catching",
                "std.effect.effect",
            }
        case _:
            return reference(node, bindings=bindings) == "std.effect.effect"


def execution(
    node: FunctionDef | AsyncFunctionDef,
    *,
    bindings: Bindings,
) -> Execution:
    match node:
        case AsyncFunctionDef():
            if any(
                std_effect(decorator, bindings=bindings)
                for decorator in node.decorator_list
            ):
                return Execution.STD | Execution.ASYNC
            return Execution.ASYNC
        case FunctionDef() if any(
            reference(decorator, bindings=bindings) == "std.effect.do"
            for decorator in node.decorator_list
        ):
            return Execution.STD
        case _:
            return Execution.SYNC


@final
@stateful
class Scope:
    bindings: Bindings
    names: FrozenList[str]
    judge: Judge
    execution: Execution = Execution.SYNC
    outside_class: Bindings | None = None
    owned: FrozenOrderedSet[Call] = FrozenOrderedSet[Call]()
    providers: FrozenOrderedSet[Call] = FrozenOrderedSet[Call]()
    provided: FrozenOrderedSet[str] = std_api.MISSING
    method: bool = False

    def lexical_parent(self) -> Bindings:
        if self.outside_class is None:
            return self.bindings
        return self.outside_class


def scan_function(
    node: FunctionDef | AsyncFunctionDef,
    *,
    scope: Scope,
) -> Iterator[Finding]:
    names = FrozenList((*scope.names, node.name))
    header = amend(scope, to(Scope, names=names))
    for value in (
        *node.decorator_list,
        *node.args.defaults,
        *node.args.kw_defaults,
    ):
        if value is not None:
            yield from scan(value, scope=header)
    bindings = scoped_bindings(
        node, outer=scope.lexical_parent(), annotations=scope.bindings
    )
    body = amend(
        scope,
        to(
            Scope,
            bindings=bindings,
            names=names,
            execution=execution(node, bindings=scope.bindings),
            outside_class=None,
            method=scope.method
            or (
                scope.outside_class is not None
                and not factory(node, scope=scope)
            ),
        ),
    )
    managed = FrozenOrderedSet(manager_owned(node, header=scope, body=body))
    providers = closing_providers(
        node, header=scope, body=body, managed=managed
    )
    entered = FrozenOrderedSet(entered_resources(node, bindings=bindings))
    scoped = amend(
        body,
        to(
            Scope,
            owned=body.owned | managed | entered,
            providers=FrozenOrderedSet(providers),
        ),
    )
    for statement in node.body:
        yield from scan(statement, scope=scoped)


def scan_lambda(node: Lambda, *, scope: Scope) -> Iterator[Finding]:
    for value in (*node.args.defaults, *node.args.kw_defaults):
        if value is not None:
            yield from scan(value, scope=scope)
    bindings = scoped_bindings(node, outer=scope.lexical_parent())
    yield from scan(
        node.body,
        scope=amend(
            scope,
            to(
                Scope,
                bindings=bindings,
                execution=Execution.SYNC,
                outside_class=None,
            ),
        ),
    )


def scan(node: AST, *, scope: Scope) -> Iterator[Finding]:
    match node:
        case FunctionDef() | AsyncFunctionDef():
            yield from scan_function(node, scope=scope)
        case ClassDef():
            yield from scan_class(node, scope=scope)
        case Lambda():
            yield from scan_lambda(node, scope=scope)
        case With():
            yield from scan_with(node, scope=scope)
        case _:
            yield from scan_children(node, scope=scope)


def scan_class(node: ClassDef, *, scope: Scope) -> Iterator[Finding]:
    header = amend(
        scope, to(Scope, names=FrozenList((*scope.names, node.name)))
    )
    for value in (*node.decorator_list, *node.bases, *node.keywords):
        yield from scan(value, scope=header)
    parent = scope.lexical_parent()
    body = amend(
        header,
        to(
            Scope,
            bindings=scoped_bindings(node, outer=parent),
            outside_class=parent,
        ),
    )
    for statement in node.body:
        yield from scan(statement, scope=body)


def scan_comprehension(
    node: ListComp | SetComp | DictComp | GeneratorExp,
    *,
    scope: Scope,
) -> Iterator[Finding]:
    first, *_ = node.generators
    yield from scan(first.iter, scope=scope)
    bindings = scoped_bindings(node, outer=scope.lexical_parent())
    scoped = amend(
        scope,
        to(
            Scope,
            bindings=bindings,
            outside_class=None,
        ),
    )
    for child in iter_child_nodes(node):
        if child is first:
            for condition in first.ifs:
                yield from scan(condition, scope=scoped)
        else:
            yield from scan(child, scope=scoped)


def supplied_work(call: Call) -> bool:
    return any(not isinstance(arg, Starred) for arg in call.args) or any(
        option.arg in {"found", "work"} for option in call.keywords
    )


def terminal_name(node: expr, *, bindings: Bindings) -> str:
    match node:
        case Call(func=configure) if not supplied_work(node):
            name = reference(configure, bindings=bindings)
            if name in {SYNC_TERMINAL, ASYNC_TERMINAL}:
                return name
            return ""
        case _:
            return reference(node, bindings=bindings)


def nested_entry(node: Call | Compare, *, scope: Scope) -> str:
    match node:
        case Call(
            func=Attribute(
                value=Call(
                    func=Attribute(value=pool, attr="submit"), args=[target, *_]
                ),
                attr="result",
            )
        ) if (
            pool_value(pool, bindings=scope.bindings)
            and reference(target, bindings=scope.bindings) == SYNC_TERMINAL
        ):
            return "waiting for a thread to call `std.runtime.run` starts a second runtime"
        case Call(func=runner):
            name = reference(runner, bindings=scope.bindings)
            if name in {SYNC_TERMINAL, ASYNC_TERMINAL} and not supplied_work(
                node
            ):
                return ""
        case (
            Compare(ops=[Gt()], comparators=[runner])
            | Compare(left=runner, ops=[Lt()])
        ):
            name = terminal_name(runner, bindings=scope.bindings)
        case _:
            return ""
    if (name == SYNC_TERMINAL and scope.execution) or (
        name == ASYNC_TERMINAL and Execution.STD in scope.execution
    ):
        return f"`{name}` starts a runtime inside running work"
    return ""


def validation_package(module: str) -> bool:
    package, _, _ = module.partition(".")
    return package in {"pydantic", "pydantic_core"}


def imports_validation(node: AST) -> bool:
    match node:
        case Import(names=imports):
            return any(validation_package(name.name) for name in imports)
        case ImportFrom(module=str() as module, level=0):
            return validation_package(module)
        case _:
            return False


def judge_boundary(
    node: AST,
    scope: Scope,
    *,
    role: ProjectRole | None = None,
) -> Iterator[Finding]:
    match node:
        case Call(func=runner) if (
            supplied_work(node)
            and reference(runner, bindings=scope.bindings) == ASYNC_TERMINAL
        ):
            found = guided_finding(
                node,
                rule=RUN_ASYNC_ARGUMENT,
                message="`std.runtime.run_async` accepts configuration options only",
                guide=HOST_ENTRY,
            )
        case _ if role == "runtime":
            return
        case Import() | ImportFrom() if imports_validation(node):
            found = guided_finding(
                node,
                rule=STD_CODECS,
                message="direct Pydantic imports bypass std codecs",
                guide=CODECS,
            )
        case Call(func=runner) if (
            supplied_work(node)
            and reference(runner, bindings=scope.bindings) == SYNC_TERMINAL
        ):
            found = guided_finding(
                node,
                rule=RUN_TERMINAL,
                message="the final pipeline step passes work to `run`",
                guide=TERMINAL,
            )
        case Compare(left=runner, ops=[Lt()]) if terminal_name(
            runner, bindings=scope.bindings
        ) in {SYNC_TERMINAL, ASYNC_TERMINAL}:
            found = guided_finding(
                node,
                rule=RUN_TERMINAL,
                message="put the runtime terminal after the pipeline",
                guide=TERMINAL,
            )
        case _:
            return
    yield amend(found, to(Finding, item=item_at(scope.names)))


def judge_runtime(
    node: AST,
    scope: Scope,
    *,
    role: ProjectRole | None,
) -> Iterator[Finding]:
    match node:
        case Call() | Compare() if message := nested_entry(node, scope=scope):
            found = guided_finding(
                node,
                rule=NESTED_EFFECT_RUN,
                message=message,
                guide=COMPOSE,
            )
        case _:
            yield from judge_boundary(node, scope, role=role)
            return
    yield amend(found, to(Finding, item=item_at(scope.names)))


def call_advice(node: Call, *, api: str, scope: Scope) -> str:
    match api:
        case path_operations.MKDIR:
            return path_operations.directory(node, bindings=scope.bindings)
        case path_operations.UNLINK:
            return path_operations.removal(node, bindings=scope.bindings)
        case path_operations.RESOLVE:
            return path_operations.resolution(
                node, bindings=scope.bindings, provided=scope.provided
            )
        case _:
            return advice(api)


def judge_io(
    node: AST,
    scope: Scope,
    *,
    writes: file_writes.Sites,
    commands: command_io.Sites,
) -> Iterator[Finding]:
    match node:
        case Call(func=callee):
            api = resolved(callee, bindings=scope.bindings)
        case _:
            return
    match api:
        case _ if api in COMMAND_APIS:
            note = command_io.recommendation(
                node, api=api, bindings=scope.bindings, site=commands.get(node)
            )
            yield diagnostic(node, api=api, names=scope.names, note=note)
            return
        case _ if api == SQLITE:
            if node not in scope.providers:
                yield diagnostic(
                    node, api=api, names=scope.names, note=DATABASE
                )
            return
        case _ if Execution.ASYNC in scope.execution or api not in APIS:
            return
        case _:
            pass
    if (site := writes.get(node)) and (
        note := file_writes.recommendation(
            site, call=node, bindings=scope.bindings
        )
    ):
        if node is site.opening:
            yield diagnostic(node, api=api, names=scope.names, note=note)
        return
    note = call_advice(node, api=api, scope=scope)
    yield diagnostic(node, api=api, names=scope.names, note=note)


def scan_children(node: AST, *, scope: Scope) -> Iterator[Finding]:
    yield from scope.judge(node, scope)
    match node:
        case ListComp() | SetComp() | DictComp() | GeneratorExp():
            yield from scan_comprehension(node, scope=scope)
            return
        case _:
            pass
    scoped = (
        amend(
            scope,
            to(Scope, bindings=scoped_bindings(node, outer=scope.bindings)),
        )
        if isinstance(node, Module)
        else scope
    )
    for child in iter_child_nodes(node):
        yield from scan(child, scope=scoped)


def findings(
    tree: Module,
    *,
    path: PurePosixPath,
    provided: OrderedSet[str],
) -> Iterator[Finding]:
    writes = file_writes.sites(tree)
    commands = command_io.sites(tree)
    return scan(
        tree,
        scope=Scope(
            bindings=BUILTINS,
            names=source(path).module.parts,
            judge=partial(judge_io, writes=writes, commands=commands),
            provided=FrozenOrderedSet(provided),
        ),
    )


def file_findings(
    text: str,
    *,
    path: PurePosixPath,
    provided: OrderedSet[str] = std_api.MISSING,
) -> Iterator[Finding]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            yield from findings(tree, path=path, provided=provided)
        case _:
            return


DIRECTORY: Final = "tempfile.mkdtemp"
SPAWNS: Final = FrozenOrderedSet(("os.posix_spawn", "os.posix_spawnp"))
FLOCK: Final = "fcntl.flock"
UNLOCK: Final = "fcntl.LOCK_UN"
THREAD_START: Final = "threading.Thread.start"
UNLOCK_DESCRIPTOR: Final = (
    "unlock the same descriptor with `fcntl.LOCK_UN` in the context manager's"
    " `finally` block"
)
CLOSE_CONNECTION: Final = (
    "use `with contextlib.closing(sqlite3.connect(...))` for explicit ownership."
    " A transaction alone leaves the connection open"
)
CLEANUP: Final = FrozenOrderedDict.of({
    DIRECTORY: runtime_inputs.SCRATCH.note,
    FLOCK: f"use `locked[exclusive()](body)` from `std.files` or {UNLOCK_DESCRIPTOR}",
    THREAD_START: "compose the work with `std.effect` so its owner waits for it to finish",
    **FrozenOrderedDict((name, SPAWN_GUIDANCE) for name in SPAWNS),
})
RUNTIME_CLEANUP: Final = FrozenOrderedDict.of({
    DIRECTORY: (
        "yield the directory from a context manager and remove the same"
        " directory with `shutil.rmtree` in its `finally` block"
    ),
    FLOCK: f"{UNLOCK_DESCRIPTOR} or close the owning descriptor there",
    THREAD_START: "keep the thread handle and `join` it before its owner exits",
    SQLITE: CLOSE_CONNECTION,
    "subprocess.Popen": (
        "start the child in a `with` block. On cancellation, stop and reap"
        " the child before leaving the block"
    ),
    **FrozenOrderedDict(
        (
            name,
            "keep the child PID and reap that child with `os.waitpid(pid, 0)`",
        )
        for name in SPAWNS
    ),
})
CONTEXT_ACQUISITIONS: Final = FrozenOrderedSet((
    "builtins.open",
    "io.open",
    "pathlib.Path.open",
    "socket.socket",
    "subprocess.Popen",
    "tempfile.NamedTemporaryFile",
    "tempfile.TemporaryDirectory",
))
CLOSABLE: Final = FrozenOrderedSet((
    SQLITE,
    "builtins.open",
    "io.open",
    "pathlib.Path.open",
    "socket.socket",
    "tempfile.NamedTemporaryFile",
))


ACQUISITIONS: Final = FrozenOrderedSet((
    SQLITE,
    *CONTEXT_ACQUISITIONS,
    *CLEANUP,
))
MANAGED_CALLS: Final = FrozenOrderedSet((*CLOSABLE, *SPAWNS, DIRECTORY))


def owned_call(node: expr, *, bindings: Bindings) -> Call | None:
    match node:
        case Call(func=callee, args=[Call() as acquire], keywords=[]) if (
            reference(callee, bindings=bindings) == "contextlib.closing"
            and resolved(acquire.func, bindings=bindings) in CLOSABLE
        ):
            return acquire
        case Call(func=callee) if (
            resolved(callee, bindings=bindings) in CONTEXT_ACQUISITIONS
        ):
            return node
        case _:
            return None


def entered_factory(node: stmt, *, bindings: Bindings) -> Name | None:
    match command_io.invocation(node):
        case Call(func=entry, args=args, keywords=options) if (
            reference(entry, bindings=bindings) == "std.effect.entered"
        ):
            named = FrozenOrderedDict(
                (option.arg, option.value) for option in options
            )
        case _:
            return None
    match args, named:
        case [Name() as manager], {"catching": _, **extra}:
            return None if extra else manager
        case [], {"manager": Name() as manager, "catching": _, **extra}:
            return None if extra else manager
        case _:
            return None


def exclusive_factory(
    node: FunctionDef | AsyncFunctionDef,
    *,
    use: Name,
) -> bool:
    for child in walk(node):
        match child:
            case Name(id=name) if name == use.id and child is not use:
                return False
            case Global(names=names) | Nonlocal(names=names) if use.id in names:
                return False
            case _:
                pass
    return True


def entered_resources(
    node: FunctionDef | AsyncFunctionDef,
    *,
    bindings: Bindings,
) -> Iterator[Call]:
    for factory, step in pairwise(node.body):
        match factory:
            case FunctionDef(
                name=name,
                decorator_list=[],
                body=[Return(value=Call() as result)],
                args=inputs,
            ) if not parameters(inputs):
                pass
            case _:
                continue
        if (
            (owner := entered_factory(step, bindings=bindings))
            and name == owner.id
            and exclusive_factory(node, use=owner)
            and (acquire := owned_call(result, bindings=bindings))
        ):
            yield acquire


def scan_with(node: With, *, scope: Scope) -> Iterator[Finding]:
    owned = FrozenOrderedSet(
        acquire
        for item in node.items
        if (acquire := owned_call(item.context_expr, bindings=scope.bindings))
        is not None
    )
    yield from scan_children(
        node, scope=amend(scope, to(Scope, owned=scope.owned | owned))
    )


def closes(node: stmt, *, name: str) -> bool:
    match node:
        case Expr(
            value=Call(
                func=Attribute(value=Name(id=receiver), attr="close"),
                args=[],
                keywords=[],
            )
        ):
            return receiver == name
        case _:
            return False


def unlocks(node: expr, *, bindings: Bindings) -> bool:
    match node:
        case BinOp(left=left, op=BitOr(), right=right):
            return unlocks(left, bindings=bindings) or unlocks(
                right, bindings=bindings
            )
        case _:
            return reference(node, bindings=bindings) == UNLOCK


def acquired_api(call: Call, *, bindings: Bindings) -> str:
    match call.func:
        case Attribute(value=Call(func=builder), attr="start") if (
            reference(builder, bindings=bindings) == "threading.Thread"
        ):
            return THREAD_START
        case callee:
            api = resolved(callee, bindings=bindings)
    match call.args:
        case [_, flags] if api == FLOCK and unlocks(flags, bindings=bindings):
            return ""
        case _:
            return api


def cleanup_matches(
    node: stmt,
    *,
    name: str,
    api: str,
    bindings: Bindings,
) -> bool:
    if api in CLOSABLE:
        return closes(node, name=name)
    match node:
        case Expr(
            value=Call(
                func=callee, args=[Name(id=target), *arguments], keywords=[]
            )
        ) if target == name:
            fn = reference(callee, bindings=bindings)
        case _:
            return False
    match fn, arguments:
        case "os.waitpid", [Constant(value=0)]:
            return api in SPAWNS
        case "shutil.rmtree", []:
            return api == DIRECTORY
        case "fcntl.flock", [flags]:
            return api == FLOCK and unlocks(flags, bindings=bindings)
        case _:
            return False


def releases(block: stmt, *, name: str, call: Call, bindings: Bindings) -> bool:
    match block:
        case Try(finalbody=[first, *_], body=body, handlers=[], orelse=[]) if (
            cleanup_matches(
                first,
                name=name,
                api=acquired_api(call, bindings=bindings),
                bindings=bindings,
            )
        ):
            return yields_resource(FrozenList(body), name=name)
        case _:
            return False


def yields_resource(body: OrderedSequence[stmt], *, name: str) -> bool:
    yielded = any(yields_name(line, name=name) for line in body)
    return yielded and not any(
        isinstance(node, Name)
        and node.id == name
        and isinstance(node.ctx, (Store, Del))
        for line in body
        for node in (line, *lexical_nodes(line))
    )


def yields_name(line: stmt, *, name: str) -> bool:
    match line:
        case Expr(value=Yield(value=Name(id=yielded))):
            return yielded == name
        case _:
            return False


def acquired(node: stmt, *, bindings: Bindings) -> tuple[str, Call] | None:
    match node:
        case (
            Assign(targets=[Name(id=name)], value=Call() as call)
            | AnnAssign(target=Name(id=name), value=Call() as call)
        ) if resolved(call.func, bindings=bindings) in MANAGED_CALLS:
            return name, call
        case Expr(value=Call(args=[Name(id=name), _]) as call) if (
            acquired_api(call, bindings=bindings) == FLOCK
        ):
            return name, call
        case _:
            return None


def transaction(items: OrderedSequence[withitem], *, name: str) -> bool:
    match items:
        case [withitem(context_expr=Name(id=target), optional_vars=None)]:
            return target == name
        case _:
            return False


def provided_connection(statement: stmt, *, bindings: Bindings) -> Call | None:
    match statement:
        case With(
            items=[
                withitem(context_expr=opening, optional_vars=Name(id=name)),
                *rest,
            ],
            body=steps,
        ):
            pass
        case _:
            return None
    if rest and not transaction(FrozenList(rest), name=name):
        return None
    match steps:
        case [With(items=items, body=nested)] if transaction(
            FrozenList(items), name=name
        ):
            steps = nested
        case _:
            pass
    if yields_resource(FrozenList(steps), name=name):
        return owned_call(opening, bindings=bindings)
    return None


def closing_providers(
    node: FunctionDef | AsyncFunctionDef,
    *,
    header: Scope,
    body: Scope,
    managed: OrderedSet[Call],
) -> Iterator[Call]:
    match node:
        case FunctionDef() if any(
            reference(decorator, bindings=header.bindings)
            == "contextlib.contextmanager"
            for decorator in node.decorator_list
        ):
            pass
        case _:
            return
    yield from managed
    for statement in node.body:
        if call := provided_connection(statement, bindings=body.bindings):
            yield call


def manager_owned(
    node: FunctionDef | AsyncFunctionDef,
    *,
    header: Scope,
    body: Scope,
) -> Iterator[Call]:
    if not any(
        reference(decorator, bindings=header.bindings)
        in {"contextlib.contextmanager", "contextlib.asynccontextmanager"}
        for decorator in node.decorator_list
    ):
        return
    for first, second in pairwise(node.body):
        yield from closed_locks(first, block=second, bindings=body.bindings)
        match acquired(first, bindings=body.bindings):
            case name, call if releases(
                second, name=name, call=call, bindings=body.bindings
            ):
                yield call
            case _:
                pass


def closed_locks(
    opening: stmt,
    *,
    block: stmt,
    bindings: Bindings,
) -> Iterator[Call]:
    match opening, block:
        case (
            Assign(targets=[Name(id=name)], value=Call(func=opened)),
            Try(
                body=steps,
                handlers=[],
                orelse=[],
                finalbody=[
                    Expr(
                        value=Call(func=close, args=[Name(id=fd)], keywords=[])
                    ),
                    *_,
                ],
            ),
        ) if (
            name == fd
            and reference(opened, bindings=bindings) == "os.open"
            and reference(close, bindings=bindings) == "os.close"
            and yields_resource(FrozenList(steps), name=name)
        ):
            for step in steps:
                match acquired(step, bindings=bindings):
                    case target, call if (
                        target == name
                        and acquired_api(call, bindings=bindings) == FLOCK
                    ):
                        yield call
                    case _:
                        pass
        case _:
            pass


def judge_acquisition(
    node: AST,
    scope: Scope,
    *,
    role: ProjectRole | None = None,
) -> Iterator[Finding]:
    match node:
        case Call() if node not in scope.owned:
            api = acquired_api(node, bindings=scope.bindings)
        case _:
            return
    if api not in ACQUISITIONS:
        return
    if role == "runtime":
        message = f"The checker cannot see which scope releases the resource from `{api}`"
        note = RUNTIME_CLEANUP.get(
            api, "acquire it in a `with` block that closes it"
        )
    elif api == SQLITE:
        message = "`sqlite3.connect` has no scope that closes the connection"
        note = (
            f"{CLOSE_CONNECTION}. For a raw pair use"
            " `key.managed(acquire, release)(argument)(work)`"
        )
    else:
        message = f"`{api}` acquires a resource outside its cleanup scope"
        note = (
            command_io.COMMAND
            if api in COMMAND_APIS
            else CLEANUP.get(api, ACQUIRE)
        )
    guidance = amend(LIFETIME, to(Guided, note=note))
    yield amend(
        guided_finding(
            node,
            rule=ACQUIRE_IN_WITH,
            message=message,
            guide=guidance,
        ),
        to(
            Finding,
            item=item_at(scope.names),
        ),
    )


def launcher_handoff(tree: Module) -> Iterator[Call]:
    match tree.body:
        case [
            *_,
            If(
                test=Compare(
                    left=Name(id="__name__"),
                    ops=[Eq()],
                    comparators=[Constant(value="__main__")],
                ),
                body=[*_, Assign(targets=[Name(id="_")], value=Call() as call)],
                orelse=[],
            ),
        ]:
            pass
        case _:
            return
    match call:
        case Call(
            func=Name(id="posix_spawnp"),
            args=[
                Name(id=program),
                Tuple(elts=[Name(id=executable), Starred(value=Name())]),
                Name(id="environ"),
            ],
            keywords=[keyword(arg="setpgroup", value=Constant(value=0))],
        ) if program == executable:
            yield call
        case _:
            return


def scanned_file(
    text: str,
    *,
    path: PurePosixPath,
    judge: Judge,
    role: ProjectRole | None = None,
) -> Iterator[Finding]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            yield from scan(
                tree,
                scope=Scope(
                    bindings=BUILTINS,
                    names=source(path).module.parts,
                    judge=judge,
                    owned=FrozenOrderedSet(launcher_handoff(tree))
                    if role == "runtime"
                    and path == PurePosixPath("src/std/_launch.py")
                    else FrozenOrderedSet(),
                ),
            )
        case _:
            return


METHOD_EFFECTS: Final = FrozenOrderedSet((
    SQLITE,
    "os.getenv",
    *COMMAND_APIS,
    *SPAWNS,
    "time.monotonic",
    "time.monotonic_ns",
    "time.perf_counter",
    "time.perf_counter_ns",
    "time.time",
    "time.time_ns",
    *(
        f"random.{name}"
        for name in (
            "choice",
            "choices",
            "getrandbits",
            "randint",
            "random",
            "randrange",
            "sample",
            "shuffle",
            "uniform",
        )
    ),
))


def creates(node: AST, *, receiver: str) -> bool:
    match node:
        case Return(value=Call(func=Name(id=name))):
            return name == receiver
        case _:
            return False


def factory(node: FunctionDef | AsyncFunctionDef, *, scope: Scope) -> bool:
    bindings = FrozenOrderedDict.of({
        "classmethod": "builtins.classmethod"
    }) | FrozenOrderedDict.of(scope.bindings)
    decorated = any(
        reference(decorator, bindings=bindings) == "builtins.classmethod"
        for decorator in node.decorator_list
    )
    return decorated and constructor_returns(node)


def constructor_returns(node: FunctionDef | AsyncFunctionDef) -> bool:
    receiver = next(iter((*node.args.posonlyargs, *node.args.args)), None)
    returned = FrozenList(
        line for line in lexical_nodes(node) if isinstance(line, Return)
    )
    return (
        receiver is not None
        and bool(returned)
        and all(creates(line, receiver=receiver.arg) for line in returned)
    )


def method_effect(node: AST, *, bindings: Bindings) -> str:
    match node:
        case Call(func=callee):
            api = resolved(callee, bindings=bindings)
            return api if api in METHOD_EFFECTS else ""
        case Attribute() | Name() if (
            reference(node, bindings=bindings) == "os.environ"
        ):
            return "os.environ"
        case _:
            return ""


def judge_collaborator(node: AST, scope: Scope) -> Iterator[Finding]:
    match node:
        case Call() | Attribute() | Name() if scope.method and (
            api := method_effect(node, bindings=scope.bindings)
        ):
            yield amend(
                guided_finding(
                    node,
                    rule=EFFECTS_ARE_COLLABORATORS,
                    message=f"`{api}` supplies a concrete effect inside a method",
                    guide=COLLABORATOR,
                ),
                to(
                    Finding,
                    item=item_at(scope.names),
                ),
            )
        case _:
            pass
