import ast
from ast import (
    AST,
    AnnAssign,
    Assign,
    AsyncFor,
    AsyncFunctionDef,
    AsyncWith,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    DictComp,
    Div,
    ExceptHandler,
    For,
    FunctionDef,
    GeneratorExp,
    If,
    Import,
    ImportFrom,
    Lambda,
    List,
    ListComp,
    Module,
    Name,
    NamedExpr,
    ParamSpec,
    SetComp,
    Slice,
    Starred,
    Subscript,
    Try,
    TryStar,
    Tuple,
    TypeAlias,
    TypeVar,
    TypeVarTuple,
    While,
    With,
    arg,
    comprehension,
    expr,
    iter_child_nodes,
    match_case,
    stmt,
    walk,
    withitem,
)
from functools import reduce
from itertools import chain
from typing import Final
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.source import unquoted
from standards_python.rules.type_applications import type_application

type Bindings = OrderedMapping[str, str]

REGEX_RESULTS: Final = FrozenOrderedDict[str, str]((
    ("re.compile", "pattern"),
    ("re.finditer", "matches"),
    ("pattern.finditer", "matches"),
    *(
        (f"{owner}.{method}", "match")
        for owner in ("re", "pattern")
        for method in ("fullmatch", "match", "search")
    ),
))
THREAD_POOL: Final = "instance:concurrent.futures.ThreadPoolExecutor"
THREAD_EXECUTORS: Final = FrozenOrderedSet((
    "concurrent.futures.ThreadPoolExecutor",
    "concurrent.futures.thread.ThreadPoolExecutor",
))
PATH_TYPE: Final = "pathlib.Path"
PATH_TYPES: Final = FrozenOrderedSet((
    PATH_TYPE,
    "pathlib.PosixPath",
    "pathlib.WindowsPath",
))
PATH_RESULTS: Final = FrozenOrderedSet((
    "absolute",
    "cwd",
    "expanduser",
    "home",
    "joinpath",
    "readlink",
    "relative_to",
    "rename",
    "replace",
    "resolve",
    "with_name",
    "with_segments",
    "with_stem",
    "with_suffix",
))
CAPABILITY: Final = "instance:std.capabilities.Capability"
CAPABILITY_TYPE: Final = "std.capabilities.Capability"
RETRY: Final = "std.capabilities.retry"
SELECTORS: Final = FrozenOrderedSet((
    CAPABILITY,
    RETRY,
    "std.files.locked",
    "std.files.published",
))
CAPABILITY_FACTORIES: Final = FrozenOrderedSet((
    CAPABILITY_TYPE,
    "std.capabilities.capability",
))
MATCH_TYPES: Final = FrozenOrderedSet(("re.Match", "typing.Match"))
PATTERN_TYPES: Final = FrozenOrderedSet(("re.Pattern", "typing.Pattern"))
COMPREHENSIONS: Final = (ListComp, SetComp, DictComp, GeneratorExp)
FUNCTIONS: Final = (FunctionDef, AsyncFunctionDef, Lambda)
LEXICAL_SCOPES: Final = (ClassDef, *FUNCTIONS, *COMPREHENSIONS)


def reference(node: expr | None, *, bindings: Bindings) -> str:
    match node:
        case Name(id=name):
            return bindings.get(name, "")
        case Attribute(value=base, attr=attribute):
            return f"{reference(base, bindings=bindings)}.{attribute}"
        case _:
            return ""


def regex_value(node: expr | None, *, bindings: Bindings) -> str:
    match node:
        case Name(id=name):
            return bindings.get(name, "")
        case Call(func=callee):
            return REGEX_RESULTS.get(reference(callee, bindings=bindings), "")
        case _:
            return ""


def regex_annotation(node: expr | None, *, bindings: Bindings) -> str:
    match node:
        case Subscript(value=base):
            return regex_annotation(base, bindings=bindings)
        case BinOp(left=left, op=BitOr(), right=right):
            return regex_annotation(
                left,
                bindings=bindings,
            ) or regex_annotation(right, bindings=bindings)
        case _:
            name = reference(node, bindings=bindings)
            if name in MATCH_TYPES:
                return "match"
            return "pattern" if name in PATTERN_TYPES else ""


def path_type(node: expr | None, *, bindings: Bindings) -> bool:
    match node:
        case Constant(value=str() as text):
            return any(
                reference(annotation, bindings=bindings) in PATH_TYPES
                for annotation in unquoted(text)
            )
        case _:
            return reference(node, bindings=bindings) in PATH_TYPES


def capability_type(node: expr | None, *, bindings: Bindings) -> str:
    base = node.value if isinstance(node, Subscript) else node
    return (
        CAPABILITY
        if reference(base, bindings=bindings) == CAPABILITY_TYPE
        else ""
    )


def selector(node: expr | None, *, bindings: Bindings) -> str:
    match node:
        case Call(func=callee):
            name = reference(callee, bindings=bindings)
            if name in CAPABILITY_FACTORIES:
                return CAPABILITY
            return RETRY if name == RETRY else ""
        case _:
            name = reference(node, bindings=bindings)
            return name if name in SELECTORS else ""


def thread_pool_type(node: expr | None, *, bindings: Bindings) -> str:
    return (
        THREAD_POOL
        if reference(node, bindings=bindings) in THREAD_EXECUTORS
        else ""
    )


def pool_value(node: expr | None, *, bindings: Bindings) -> str:
    match node:
        case Call(func=constructor):
            return thread_pool_type(constructor, bindings=bindings)
        case _:
            return (
                THREAD_POOL
                if reference(node, bindings=bindings) == THREAD_POOL
                else ""
            )


def typed_binding(node: expr | None, *, bindings: Bindings) -> str:
    return (
        PATH_TYPE
        if path_type(node, bindings=bindings)
        else capability_type(node, bindings=bindings)
        or thread_pool_type(node, bindings=bindings)
        or regex_annotation(node, bindings=bindings)
    )


def path_value(node: expr | None, *, bindings: Bindings) -> bool:
    match node:
        case BinOp(left=root, op=Div()) | Attribute(value=root, attr="parent"):
            return path_value(root, bindings=bindings)
        case Call(func=Attribute(value=root, attr=method)) if (
            method in PATH_RESULTS
        ):
            return path_value(root, bindings=bindings)
        case Call(func=constructor):
            return reference(constructor, bindings=bindings) in PATH_TYPES
        case _:
            return reference(node, bindings=bindings) in PATH_TYPES


def value_binding(node: expr | None, *, bindings: Bindings) -> str:
    return (
        PATH_TYPE
        if path_value(node, bindings=bindings)
        else selector(node, bindings=bindings)
        or pool_value(node, bindings=bindings)
        or regex_value(node, bindings=bindings)
    )


def bound_targets(node: expr, *, value: str) -> Iterator[tuple[str, str]]:
    match node:
        case Name():
            yield node.id, value
        case Tuple() | List():
            for element in node.elts:
                yield from bound_targets(element, value="")
        case Starred():
            yield from bound_targets(node.value, value="")
        case _:
            pass


def imported_module(alias: ast.alias) -> tuple[str, str]:
    if alias.asname:
        return alias.asname, alias.name
    local, _, _ = alias.name.partition(".")
    return local, local


def declarations(node: AST) -> Iterator[tuple[str, str]]:
    match node:
        case Import():
            yield from (imported_module(alias) for alias in node.names)
        case ImportFrom(module=str() as module, level=0):
            yield from (
                (alias.asname or alias.name, f"{module}.{alias.name}")
                for alias in node.names
            )
        case ImportFrom():
            yield from (
                (alias.asname or alias.name, "") for alias in node.names
            )
        case ClassDef():
            yield node.name, ""
        case TypeAlias():
            yield from bound_targets(node.name, value="")
        case _:
            pass


def assignments(node: AST, *, bindings: Bindings) -> Iterator[tuple[str, str]]:
    match node:
        case FunctionDef(name=name, returns=annotation) if (
            capability_type(annotation, bindings=bindings) == CAPABILITY
        ):
            yield name, CAPABILITY_TYPE
        case FunctionDef(name=name) | AsyncFunctionDef(name=name):
            yield name, ""
        case Assign(targets=targets, value=expression):
            value = value_binding(expression, bindings=bindings)
            yield from chain.from_iterable(
                bound_targets(target, value=value) for target in targets
            )
        case withitem(context_expr=manager, optional_vars=expr() as target):
            yield from bound_targets(
                target, value=pool_value(manager, bindings=bindings)
            )
        case NamedExpr(target=target, value=expression):
            yield from bound_targets(
                target,
                value=value_binding(expression, bindings=bindings),
            )
        case AnnAssign(target=target, annotation=annotation, value=expression):
            value = typed_binding(
                annotation,
                bindings=bindings,
            ) or value_binding(expression, bindings=bindings)
            yield from bound_targets(target, value=value)
        case (
            For(target=target, iter=items)
            | AsyncFor(target=target, iter=items)
            | comprehension(target=target, iter=items)
        ):
            value = (
                "match"
                if regex_value(items, bindings=bindings) == "matches"
                else ""
            )
            yield from bound_targets(target, value=value)
        case _:
            yield from declarations(node)


def blocks(node: AST) -> Iterator[Iterable[stmt]]:
    match node:
        case Try() | TryStar():
            yield node.body
            yield node.orelse
            yield node.finalbody
        case If() | For() | AsyncFor() | While():
            yield node.body
            yield node.orelse
        case With() | AsyncWith() | ExceptHandler() | match_case():
            yield node.body
        case _:
            pass


def suites(node: AST) -> Iterator[Iterable[stmt]]:
    match node:
        case Module() | ClassDef() | FunctionDef() | AsyncFunctionDef():
            yield node.body
        case _:
            yield from blocks(node)


def lexical_nodes(node: AST) -> Iterator[AST]:
    for child in iter_child_nodes(node):
        yield child
        match child:
            case (
                ClassDef()
                | FunctionDef()
                | AsyncFunctionDef()
                | Lambda()
                | ListComp()
                | SetComp()
                | DictComp()
                | GeneratorExp()
            ):
                pass
            case _:
                yield from lexical_nodes(child)


type Scope = FrozenOrderedDict[str, str]


def type_parameters(node: AST) -> Iterator[tuple[str, str]]:
    match node:
        case ClassDef() | FunctionDef() | AsyncFunctionDef():
            yield from (
                (parameter.name, "")
                for parameter in node.type_params
                if isinstance(parameter, TypeVar | ParamSpec | TypeVarTuple)
            )
        case _:
            pass


def parameter_bindings(
    node: AST,
    *,
    visible: Bindings,
) -> Iterator[tuple[str, str]]:
    match node:
        case FunctionDef() | AsyncFunctionDef() | Lambda():
            yield from (
                (child.arg, typed_binding(child.annotation, bindings=visible))
                for child in walk(node.args)
                if isinstance(child, arg)
            )
        case _:
            pass


def bound(scope: tuple[Scope, Scope], child: AST) -> tuple[Scope, Scope]:
    declared, visible = scope
    binding = FrozenOrderedDict(
        (name, value if declared.get(name, value) == value else "")
        for name, value in assignments(child, bindings=visible)
    )
    return declared | binding, visible | binding


def scoped_bindings(
    node: AST,
    *,
    outer: Bindings,
    annotations: Bindings | None = None,
) -> Bindings:
    nodes = FrozenList(lexical_nodes(node))
    declared = FrozenOrderedDict((
        *chain.from_iterable(map(declarations, nodes)),
        *type_parameters(node),
    ))
    visible = FrozenOrderedDict.of(outer) | declared
    parameters = FrozenOrderedDict(
        parameter_bindings(
            node, visible=annotations if annotations is not None else visible
        )
    )
    _, found = reduce(
        bound,
        nodes,
        (declared | parameters, visible | parameters),
    )
    return found


def runtime_nodes(
    node: AST,
    *,
    bindings: Bindings,
    annotations: OrderedSet[AST],
    kinds: SymbolKinds,
) -> Iterator[Subscript]:
    scoped = (
        scoped_bindings(node, outer=bindings)
        if isinstance(node, (Module, *LEXICAL_SCOPES))
        else bindings
    )
    match node:
        case Subscript() if node not in annotations:
            match node.slice:
                case Slice():
                    pass
                case _ if (
                    type_application(node, kinds=kinds) is None
                    and regex_value(node.value, bindings=scoped) != "match"
                    and not selector(node.value, bindings=scoped)
                ):
                    yield node
                case _:
                    pass
        case _:
            pass
    for child in iter_child_nodes(node):
        yield from runtime_nodes(
            child,
            bindings=scoped,
            annotations=annotations,
            kinds=kinds,
        )


def subscriptions(
    tree: Module,
    *,
    annotations: OrderedSequence[expr],
    kinds: SymbolKinds,
) -> Iterator[Subscript]:
    return runtime_nodes(
        tree,
        bindings=FrozenOrderedDict(),
        annotations=FrozenOrderedSet(
            node for annotation in annotations for node in walk(annotation)
        ),
        kinds=kinds,
    )
