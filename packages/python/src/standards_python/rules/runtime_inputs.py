from ast import (
    AnnAssign,
    Assign,
    Attribute,
    Await,
    BinOp,
    BitOr,
    BoolOp,
    Call,
    ClassDef,
    Constant,
    Dict,
    Expr,
    FunctionDef,
    Name,
    Or,
    Return,
    RShift,
    Subscript,
    Try,
    YieldFrom,
    arg,
    expr,
    walk,
)
from itertools import pairwise
from typing import Final
lazy from ast import Module, stmt
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePosixPath

from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Ok
lazy from checks.base.ast_grep import Match
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedMapping, OrderedSet

from standards_python.rules.catalog import (
    COMMAND_ENVIRONMENT,
    SCRATCH_DIRECTORY,
)
from standards_python.rules.data_index import suites
from standards_python.rules.record_fields import qualified
from standards_python.rules.rewrite_bindings import CONSTRUCTORS
from standards_python.rules.source import Finding, guided_finding
from standards_python.rules.vendor_literals import (
    IMMUTABLE_LITERALS,
    source_position,
)
lazy from standards_python.rules.type_applications import IndexSymbols

ENVIRONMENT: Final = "std.effect.Environment"
FOREGROUND: Final = FrozenOrderedSet(
    "std.command.executed", "std.command.shown", "std.command.command_lines"
)
COMMANDS: Final = FOREGROUND | FrozenOrderedSet("std.command.detached")
ALLOCATE: Final = "std.files.allocate_directory"
DIRECTORIES: Final = FrozenOrderedSet("std.files.temp_directory", ALLOCATE)
OVERLAY: Final = Guided(
    note=(
        "provide the environment once at the runtime boundary. When the std pin"
        " supports inheritance, omit both keywords to inherit it or use"
        " `argv >> executed(env_add=overrides)` to overlay values at execution."
        " Keep `env=` for a full replacement, including `env={}`."
        " Supplying both is an error. Check the Environment requirement before changing a host copy"
    ),
    topic=Topic.FUNCTIONS,
)
LIFETIME: Final = (
    "use `std.files.temp_directory` for scratch space. For one check, bind"
    ' `during = workspace.built_by(temp_directory(prefix="check-"))` on a'
    " `workspace` capability for Path, then return `during(workspace >> check)`."
    " The directory closes before the next step, including on failure or cancellation."
    " A bare `temp_directory() >> check` lasts until the enclosing scope exits."
    " Use `std.files.allocate_directory` when the caller owns cleanup"
)
SCRATCH: Final = Guided(
    note=(
        f"{LIFETIME}. When the std pin supports runtime temporary directories,"
        " omit `inside=` to read TMPDIR from the active Environment at execution."
        " An empty or missing TMPDIR uses the system default."
        " Keep a concrete `inside=path` for staging or an isolated tool environment."
        " Review any changes in cleanup error handling"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    COMMAND_ENVIRONMENT: OVERLAY,
    SCRATCH_DIRECTORY: SCRATCH,
})


def service(
    owner: SymbolFact,
    *,
    kinds: SymbolKinds,
) -> FunctionDef | None:
    match kinds.definition(owner):
        case Defined(node=FunctionDef(returns=expr() as result) as function):
            pass
        case _:
            return None
    return (
        function
        if any(
            qualified(kinds.resolve_annotation(value, owner=owner))
            == ENVIRONMENT
            for value in walk(result)
            if isinstance(value, Name | Attribute)
        )
        else None
    )


def accepts_overlay(
    function: FunctionDef,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> bool:
    match function.args.kwarg:
        case None:
            return any(
                item.arg == "env_add" for item in function.args.kwonlyargs
            )
        case arg(annotation=Subscript(slice=options)):
            fact = kinds.resolve_annotation(options, owner=owner)
        case _:
            return False
    if fact is None:
        return False
    match kinds.definition(fact):
        case Defined(node=ClassDef(body=fields)):
            return any(
                isinstance(field, AnnAssign)
                and isinstance(field.target, Name)
                and field.target.id == "env_add"
                for field in fields
            )
        case _:
            return False


def host(node: expr, *, kinds: SymbolKinds) -> bool:
    return qualified(kinds.resolve(node)) == "os.environ"


def active(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case (
            Await(value=Call() as request) | YieldFrom(value=Call() as request)
        ):
            match request:
                case Call(
                    func=Attribute(value=provider, attr="need"),
                    args=[],
                    keywords=[],
                ):
                    return qualified(kinds.resolve(provider)) == ENVIRONMENT
                case _:
                    return False
        case _:
            return False


def base(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Name() if fact := kinds.resolve(node):
            match kinds.definition(fact):
                case Defined(value=expr() as value) if active(
                    value, kinds=kinds
                ):
                    return True
                case _:
                    return qualified(fact) == "os.environ"
        case _:
            return host(node, kinds=kinds) or active(node, kinds=kinds)


def copied(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Call(
            func=Attribute(value=source, attr="copy"), args=[], keywords=[]
        ):
            return host(source, kinds=kinds)
        case Call(func=callee, args=[source], keywords=[]):
            return qualified(kinds.resolve(callee)) == "builtins.dict" and host(
                source, kinds=kinds
            )
        case _:
            return False


def overlaid(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case (
            Dict(keys=[None, *_], values=[source, *_])
            | BinOp(left=source, op=BitOr())
        ):
            return base(source, kinds=kinds) or copied(source, kinds=kinds)
        case _:
            return copied(node, kinds=kinds)


def system_temp(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Call(func=callee, args=[], keywords=[]):
            return qualified(kinds.resolve(callee)) == "tempfile.gettempdir"
        case _:
            return False


def tmpdir(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Call(
            func=Attribute(value=parent, attr="get"),
            args=[Constant(value="TMPDIR"), *defaults],
            keywords=[],
        ) if host(parent, kinds=kinds):
            return not defaults or all(
                system_temp(item, kinds=kinds) for item in defaults
            )
        case _:
            return False


def default_parent(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Call(func=callee, args=[path], keywords=[]) if (
            qualified(kinds.resolve(callee)) == "pathlib.Path"
        ):
            return default_parent(path, kinds=kinds)
        case BoolOp(op=Or(), values=[setting, fallback]):
            return tmpdir(setting, kinds=kinds) and system_temp(
                fallback, kinds=kinds
            )
        case _:
            return system_temp(node, kinds=kinds) or tmpdir(node, kinds=kinds)


def awaited(node: stmt) -> Call | None:
    match node:
        case Return(value=value) | Expr(value=value) | Assign(value=value):
            match value:
                case (
                    Await(value=Call() as call)
                    | YieldFrom(value=Call() as call)
                    | Await(value=BinOp(op=RShift(), right=Call() as call))
                    | YieldFrom(value=BinOp(op=RShift(), right=Call() as call))
                ):
                    return call
                case _:
                    return None
        case _:
            return None


def cleanup(node: stmt, *, name: str, kinds: SymbolKinds) -> bool:
    match node:
        case Try(
            body=[step],
            handlers=[],
            orelse=[],
            finalbody=[Expr(value=Call(func=remove, args=[Name(id=folder)]))],
        ) if (
            folder == name
            and qualified(kinds.resolve(remove)) == "shutil.rmtree"
        ):
            call = awaited(step)
            return (
                call is not None
                and qualified(kinds.resolve(call.func)) in FOREGROUND
                and any(
                    isinstance(value, Name) and value.id == name
                    for value in walk(call)
                )
            )
        case _:
            return False


def short_scopes(tree: Module, *, kinds: SymbolKinds) -> Iterator[Call]:
    for node in walk(tree):
        for suite in suites(node):
            for first, second in pairwise(suite):
                match first:
                    case Assign(targets=[Name(id=name)]) if (
                        isinstance(second, Try)
                        and (call := awaited(first))
                        and qualified(kinds.resolve(call.func)) == ALLOCATE
                        and cleanup(second, name=name, kinds=kinds)
                    ):
                        yield call
                    case _:
                        pass


def inputs(call: Call) -> OrderedMapping[str, expr]:
    return FrozenOrderedDict.of_pairs(
        (item.arg, item.value) for item in call.keywords if item.arg
    )


def command_issue(
    call: Call,
    *,
    value: expr,
    kinds: SymbolKinds,
) -> Finding | None:
    target = kinds.resolve(call.func)
    if (
        target is None
        or qualified(target) not in COMMANDS
        or not overlaid(value, kinds=kinds)
    ):
        return None
    declaration = service(target, kinds=kinds)
    if declaration is None or not accepts_overlay(
        declaration, owner=target, kinds=kinds
    ):
        return None
    return guided_finding(
        value,
        rule=COMMAND_ENVIRONMENT,
        message="This command rebuilds a complete environment to pass overrides",
        guide=OVERLAY,
    )


def use_parent(parent: expr | None, *, kinds: SymbolKinds) -> bool:
    return parent is not None and default_parent(parent, kinds=kinds)


def directory(call: Call, *, kinds: SymbolKinds) -> bool:
    target = kinds.resolve(call.func)
    return (
        target is not None
        and qualified(target) in DIRECTORIES
        and service(target, kinds=kinds) is not None
    )


def eligible(call: Call, *, scoped: OrderedSet[Call]) -> bool:
    if any(item.arg is None or item.arg == "env_add" for item in call.keywords):
        return False
    return call in scoped or any(
        item.arg in {"env", "inside"} for item in call.keywords
    )


def handles_parent(outer: Call, *, inner: Call, kinds: SymbolKinds) -> bool:
    parent = inputs(outer).get("inside")
    return (
        parent is inner
        and eligible(outer, scoped=FrozenOrderedSet())
        and default_parent(inner, kinds=kinds)
        and directory(outer, kinds=kinds)
    )


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    scopes = FrozenOrderedSet.of(short_scopes(tree, kinds=kinds))
    calls = (
        node
        for node in walk(tree)
        if isinstance(node, Call) and eligible(node, scoped=scopes)
    )
    for call in calls:
        options = inputs(call)
        if (value := options.get("env")) and (
            issue := command_issue(call, value=value, kinds=kinds)
        ):
            yield issue
        if (
            call in scopes or use_parent(options.get("inside"), kinds=kinds)
        ) and directory(call, kinds=kinds):
            yield guided_finding(
                call,
                rule=SCRATCH_DIRECTORY,
                message="Choose the temporary parent and lifetime in the active check",
                guide=SCRATCH,
            )


def overlays(
    path: PurePosixPath,
    *,
    text: str,
    index: IndexSymbols,
) -> Iterator[tuple[int, int]]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            pass
        case _:
            return
    kinds = index(tree, path)
    lines = FrozenList.of(text.encode().splitlines())
    for issue in findings(tree, kinds=kinds):
        if issue.scope == COMMAND_ENVIRONMENT:
            yield source_position(issue.line, issue.column, lines=lines)


def without_overlays(
    matches: Iterable[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
    index: IndexSymbols,
) -> Iterator[Match]:
    candidates = FrozenList.of(matches)
    paths = FrozenOrderedSet.of(
        item.path
        for item in candidates
        if item.rule in {IMMUTABLE_LITERALS, CONSTRUCTORS}
    )
    covered = FrozenOrderedDict.of_pairs(
        (path, FrozenOrderedSet.of(overlays(path, text=text, index=index)))
        for path in paths
        if (text := sources.get(path)) and "env" in text
    )
    return (
        item
        for item in candidates
        if item.rule not in {IMMUTABLE_LITERALS, CONSTRUCTORS}
        or (item.line, item.column) not in covered.get(item.path, ())
    )
