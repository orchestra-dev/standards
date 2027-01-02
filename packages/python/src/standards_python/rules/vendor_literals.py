from ast import (
    AST,
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Attribute,
    Call,
    ClassDef,
    Constant,
    Del,
    Dict,
    FunctionDef,
    Global,
    IfExp,
    Lambda,
    List,
    MatchMapping,
    Module,
    Name,
    Nonlocal,
    Starred,
    Store,
    Subscript,
    arg,
    expr,
    iter_child_nodes,
)
from enum import Enum, auto
from itertools import islice
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.imports import parsed_module
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import tallied
from std.result import Ok
lazy from checks.base.ast_grep import Match

from standards_python.rules.data_index import (
    LEXICAL_SCOPES,
    Bindings,
    declarations,
    lexical_nodes,
    reference,
)
from standards_python.rules.module_reach import bound_names

IMMUTABLE_LITERALS: Final = "immutable-literals"
MCP_SERVERS: Final = FrozenOrderedSet(
    "mcp.server.mcpserver.MCPServer",
    "mcp.server.mcpserver.server.MCPServer",
    "mcp.server.MCPServer",
)
REPOSITORY: Final = "pygit2.Repository"
SERVER_INSTANCE: Final = "instance:MCPServer"
REPOSITORY_INSTANCE: Final = "instance:Repository"
INSTANCES: Final = FrozenOrderedDict[str, str](
    *((server, SERVER_INSTANCE) for server in MCP_SERVERS),
    (REPOSITORY, REPOSITORY_INSTANCE),
    ("pygit2.repository.Repository", REPOSITORY_INSTANCE),
    ("pygit2.init_repository", REPOSITORY_INSTANCE),
)


def unbound_names(node: AST) -> Iterator[str]:
    match node:
        case Name(id=name, ctx=Del()) | MatchMapping(rest=str() as name):
            yield name
        case Attribute(value=Name(id=name), ctx=Store() | Del()):
            yield name
        case Global(names=names) | Nonlocal(names=names):
            yield from names
        case _:
            yield from bound_names(node)


def declared_type(annotation: expr | None, *, bindings: Bindings) -> str:
    base = annotation.value if isinstance(annotation, Subscript) else annotation
    return INSTANCES.get(reference(base, bindings=bindings), "")


def receiver(node: expr, *, bindings: Bindings) -> str:
    match node:
        case Call(func=constructor):
            return INSTANCES.get(reference(constructor, bindings=bindings), "")
        case _:
            return reference(node, bindings=bindings)


def initialized(node: AST, *, bindings: Bindings) -> Iterator[tuple[str, str]]:
    match node:
        case AnnAssign(target=Name(id=name), value=value) if value is not None:
            yield name, receiver(value, bindings=bindings)
        case Assign(targets=[Name(id=name)], value=value):
            yield name, receiver(value, bindings=bindings)
        case _:
            pass


def scoped(node: AST, *, outer: Bindings) -> Bindings:
    nodes = FrozenList.of(lexical_nodes(node))
    counts = (
        name for current in nodes for name in unbound_names(current)
    ) ^ tallied()
    shadowed = FrozenOrderedDict.of_pairs((name, "") for name in counts)
    imported = declarations_in(node)
    bindings = (
        FrozenOrderedDict.of(outer)
        | shadowed
        | FrozenOrderedDict.of_pairs(
            (name, value) for name, value in imported if counts.get(name) == 1
        )
    )
    return bindings | FrozenOrderedDict(
        *(
            (parameter.arg, declared_type(parameter.annotation, bindings=outer))
            for parameter in nodes
            if isinstance(parameter, arg) and counts.get(parameter.arg) == 1
        ),
        *(
            (name, value)
            for statement in statements(node)
            for name, value in initialized(statement, bindings=bindings)
            if counts.get(name) == 1
        ),
    )


def statements(node: AST) -> OrderedSequence[AST]:
    match node:
        case Module() | ClassDef() | FunctionDef() | AsyncFunctionDef():
            return FrozenList.of(node.body)
        case _:
            return FrozenList()


def declarations_in(node: AST) -> Iterator[tuple[str, str]]:
    return (
        entry
        for statement in statements(node)
        for entry in declarations(statement)
    )


def resolved_nodes(
    node: AST,
    *,
    bindings: Bindings,
    class_outer: Bindings | None = None,
) -> Iterator[tuple[AST, Bindings]]:
    yield node, bindings
    enclosing = class_outer if class_outer is not None else bindings
    visible = (
        scoped(node, outer=enclosing)
        if isinstance(node, (Module, *LEXICAL_SCOPES))
        else bindings
    )
    outer = enclosing if isinstance(node, ClassDef) else None
    for child in iter_child_nodes(node):
        yield from resolved_nodes(
            child,
            bindings=visible if in_body(node, child=child) else bindings,
            class_outer=outer if isinstance(child, LEXICAL_SCOPES) else None,
        )


def in_body(node: AST, *, child: AST) -> bool:
    match node:
        case FunctionDef() | AsyncFunctionDef() | ClassDef():
            return child in node.body
        case Lambda():
            return child is node.body
        case _:
            return True


def calls(tree: Module) -> Iterator[tuple[Call, Bindings]]:
    return (
        (node, bindings)
        for node, bindings in resolved_nodes(tree, bindings=FrozenOrderedDict())
        if isinstance(node, Call)
    )


def fixed_mcp_server(call: Call, *, bindings: Bindings) -> bool:
    if reference(call.func, bindings=bindings) not in MCP_SERVERS:
        return False
    match call:
        case Call(args=[Constant(value=str())], keywords=[]):
            return True
        case Call(args=[], keywords=[item]):
            return (
                item.arg == "name"
                and isinstance(item.value, Constant)
                and isinstance(item.value.value, str)
            )
        case _:
            return False


def arg_at(call: Call, index: int, *, name: str) -> expr | None:
    if any(isinstance(argument, Starred) for argument in call.args):
        return None
    if len(call.args) > index:
        return next(islice(call.args, index, None), None)
    return next(
        (item.value for item in call.keywords if item.arg == name), None
    )


def call_displays(call: Call, *, bindings: Bindings) -> Iterator[List | Dict]:
    match call.func:
        case Attribute(value=owner, attr="create_commit") if (
            receiver(owner, bindings=bindings) == REPOSITORY_INSTANCE
        ):
            yield from displays(
                arg_at(call, 5, name=""), kind=DisplayShape.LIST
            )
        case Attribute(value=owner, attr="call_tool") if (
            receiver(owner, bindings=bindings) == SERVER_INSTANCE
        ):
            yield from displays(
                arg_at(call, 1, name="arguments"), kind=DisplayShape.DICT
            )
        case _ if reference(call.func, bindings=bindings) == "pytest.main":
            yield from displays(
                arg_at(call, 0, name="args"), kind=DisplayShape.LIST
            )
        case _:
            pass


class DisplayShape(Enum):
    LIST = auto()
    DICT = auto()


def displays(node: expr | None, *, kind: DisplayShape) -> Iterator[List | Dict]:
    match node:
        case IfExp(body=then, orelse=otherwise):
            yield from displays(then, kind=kind)
            yield from displays(otherwise, kind=kind)
        case List() if kind is DisplayShape.LIST:
            yield node
        case Dict() if kind is DisplayShape.DICT:
            yield node
        case _:
            pass


def source_position(
    line: int,
    offset: int,
    *,
    lines: OrderedSequence[bytes],
) -> tuple[int, int]:
    return line, len(next(islice(lines, line - 1, None))[:offset].decode())


def positions(path: PurePosixPath, *, text: str) -> OrderedSet[tuple[int, int]]:
    if not any(module in text for module in ("pytest", "pygit2", "mcp")):
        return FrozenOrderedSet()
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            pass
        case _:
            return FrozenOrderedSet()
    lines = FrozenList.of(text.encode().splitlines())
    return FrozenOrderedSet.of(
        source_position(display.lineno, display.col_offset, lines=lines)
        for call, bindings in calls(tree)
        for display in call_displays(call, bindings=bindings)
    )


def reported(
    matches: Iterable[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[Match]:
    candidates = FrozenList.of(matches)
    paths = FrozenOrderedSet.of(
        match.path for match in candidates if match.rule == IMMUTABLE_LITERALS
    )
    allowed = FrozenOrderedDict.of_pairs(
        (path, positions(path, text=text))
        for path, text in sources.items()
        if path in paths
    )
    return (
        match
        for match in candidates
        if match.rule != IMMUTABLE_LITERALS
        or (match.line, match.column) not in allowed.get(match.path, ())
    )
