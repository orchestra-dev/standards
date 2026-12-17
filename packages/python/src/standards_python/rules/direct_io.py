from ast import (
    AST,
    AsyncFunctionDef,
    Attribute,
    Call,
    ClassDef,
    DictComp,
    FunctionDef,
    GeneratorExp,
    Lambda,
    ListComp,
    Module,
    SetComp,
    iter_child_nodes,
)
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, final
lazy from ast import expr
lazy from collections.abc import Callable, Iterator

from checks.base.guidance import Guided, Topic
from checks.base.imports import source
from checks.base.items import item_at
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.record import stateful
from std.result import Ok
lazy from std.collections import OrderedSequence

from standards_python.rules.catalog import DIRECT_IO
from standards_python.rules.data_index import (
    PATH_TYPE,
    PATH_TYPES,
    reference,
    scoped_bindings,
)
from standards_python.rules.items import parsed_module
from standards_python.rules.source import (
    Finding,
    guided_finding,
)
lazy from standards_python.rules.data_index import Bindings

EFFECT: Final = Guided(
    note="move the call into an async `@effect` function",
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({DIRECT_IO: EFFECT})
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
    "popen",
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
    "system",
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
    "io.open",
    "sqlite3.connect",
    *(
        f"{module}.{operation}"
        for module, operations in (
            (PATH_TYPE, PATH_METHODS),
            ("os", OS),
            ("os.path", OS_PATH),
            ("shutil", SHUTIL),
            ("socket", SOCKETS),
            ("subprocess", PROCESSES),
            ("tempfile", TEMPORARY),
        )
        for operation in operations
    ),
))
ALTERNATIVES: Final = FrozenOrderedDict.of({
    "os.system": "std.command.command",
    "pathlib.Path.read_bytes": "std.files.read_bytes",
    "pathlib.Path.write_bytes": "std.files.write_bytes",
    "tempfile.TemporaryDirectory": "std.files.temp_directory",
    **FrozenOrderedDict(
        (f"subprocess.{name}", "std.command.command")
        for name in ("run", "call", "check_call", "check_output")
    ),
})


def resolved(node: expr, *, bindings: Bindings) -> str:
    match node:
        case Attribute(value=Call(func=constructor), attr=name) if (
            reference(constructor, bindings=bindings) in PATH_TYPES
        ):
            return f"{PATH_TYPE}.{name}"
        case Attribute(value=receiver, attr=name) if (
            reference(receiver, bindings=bindings) in PATH_TYPES
        ):
            return f"{PATH_TYPE}.{name}"
        case _:
            return reference(node, bindings=bindings)


def advice(api: str) -> str:
    if alternative := ALTERNATIVES.get(api):
        return f"use `{alternative}` or {EFFECT.note}"
    if api == f"{PATH_TYPE}.read_text":
        return f"use `std.stream.file_lines` for line-by-line reads or {EFFECT.note}"
    return EFFECT.note


def diagnostic(node: Call, *, api: str, names: OrderedSequence[str]) -> Finding:
    return replace(
        guided_finding(
            node,
            rule=DIRECT_IO,
            message=f"`{api}` does I/O outside an async body",
            guide=replace(EFFECT, note=advice(api)),
        ),
        item=item_at(names),
    )


type Judge = Callable[[AST, Scope], Iterator[Finding]]


@final
@stateful
class Scope:
    bindings: Bindings
    names: FrozenList[str]
    judge: Judge
    asynchronous: bool = False
    outside_class: Bindings | None = None

    def lexical_parent(self) -> Bindings:
        if self.outside_class is None:
            return self.bindings
        return self.outside_class


def scan_function(
    node: FunctionDef | AsyncFunctionDef, *, scope: Scope
) -> Iterator[Finding]:
    names = FrozenList((*scope.names, node.name))
    header = replace(scope, names=names)
    for value in (
        *node.decorator_list,
        *node.args.defaults,
        *node.args.kw_defaults,
    ):
        if value is not None:
            yield from scan(value, scope=header)
    body = replace(
        scope,
        bindings=scoped_bindings(
            node, outer=scope.lexical_parent(), annotations=scope.bindings
        ),
        names=names,
        asynchronous=isinstance(node, AsyncFunctionDef),
        outside_class=None,
    )
    for statement in node.body:
        yield from scan(statement, scope=body)


def scan_lambda(node: Lambda, *, scope: Scope) -> Iterator[Finding]:
    for value in (*node.args.defaults, *node.args.kw_defaults):
        if value is not None:
            yield from scan(value, scope=scope)
    yield from scan(
        node.body,
        scope=replace(
            scope,
            bindings=scoped_bindings(node, outer=scope.lexical_parent()),
            asynchronous=False,
            outside_class=None,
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
        case _:
            yield from scan_children(node, scope=scope)


def scan_class(node: ClassDef, *, scope: Scope) -> Iterator[Finding]:
    header = replace(scope, names=FrozenList((*scope.names, node.name)))
    for value in (*node.decorator_list, *node.bases, *node.keywords):
        yield from scan(value, scope=header)
    body = replace(
        header,
        bindings=scoped_bindings(node, outer=scope.lexical_parent()),
        outside_class=scope.lexical_parent(),
    )
    for statement in node.body:
        yield from scan(statement, scope=body)


def scan_comprehension(
    node: ListComp | SetComp | DictComp | GeneratorExp, *, scope: Scope
) -> Iterator[Finding]:
    first, *_ = node.generators
    yield from scan(first.iter, scope=scope)
    scoped = replace(
        scope,
        bindings=scoped_bindings(node, outer=scope.lexical_parent()),
        outside_class=None,
    )
    for child in iter_child_nodes(node):
        if child is first:
            for condition in first.ifs:
                yield from scan(condition, scope=scoped)
        else:
            yield from scan(child, scope=scoped)


def judge_io(node: AST, scope: Scope) -> Iterator[Finding]:
    if scope.asynchronous:
        return
    match node:
        case Call(func=callee):
            api = resolved(callee, bindings=scope.bindings)
            if api in APIS:
                yield diagnostic(node, api=api, names=scope.names)
        case _:
            pass


def scan_children(node: AST, *, scope: Scope) -> Iterator[Finding]:
    yield from scope.judge(node, scope)
    match node:
        case ListComp() | SetComp() | DictComp() | GeneratorExp():
            yield from scan_comprehension(node, scope=scope)
            return
        case _:
            pass
    scoped = (
        replace(scope, bindings=scoped_bindings(node, outer=scope.bindings))
        if isinstance(node, Module)
        else scope
    )
    for child in iter_child_nodes(node):
        yield from scan(child, scope=scoped)


def findings(tree: Module, *, path: PurePosixPath) -> Iterator[Finding]:
    return scan(
        tree,
        scope=Scope(
            bindings=BUILTINS,
            names=source(path).module.parts,
            judge=judge_io,
        ),
    )


def file_findings(text: str, *, path: PurePosixPath) -> Iterator[Finding]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            yield from findings(tree, path=path)
        case _:
            return
