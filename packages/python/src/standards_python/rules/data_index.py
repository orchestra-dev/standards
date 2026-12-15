import ast
from ast import (
    AST,
    AnnAssign,
    Assign,
    AsyncFor,
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    DictComp,
    For,
    FunctionDef,
    GeneratorExp,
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
    Tuple,
    TypeAlias,
    TypeVar,
    TypeVarTuple,
    arg,
    comprehension,
    expr,
    iter_child_nodes,
    walk,
)
from functools import reduce
from itertools import chain
from typing import Final
lazy from collections.abc import Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
lazy from librarian.core.symbol_kinds import SymbolKinds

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
        case ImportFrom():
            yield from (
                (alias.asname or alias.name, f"{node.module}.{alias.name}")
                for alias in node.names
            )
        case ClassDef():
            yield node.name, ""
        case TypeAlias():
            yield from bound_targets(node.name, value="")
        case _:
            pass


def assignments(node: AST, *, bindings: Bindings) -> Iterator[tuple[str, str]]:
    match node:
        case FunctionDef(name=name) | AsyncFunctionDef(name=name):
            yield name, ""
        case Assign(targets=targets, value=expression):
            value = regex_value(expression, bindings=bindings)
            yield from chain.from_iterable(
                bound_targets(target, value=value) for target in targets
            )
        case NamedExpr(target=target, value=expression):
            yield from bound_targets(
                target,
                value=regex_value(expression, bindings=bindings),
            )
        case AnnAssign(target=target, annotation=annotation, value=expression):
            value = regex_annotation(
                annotation,
                bindings=bindings,
            ) or regex_value(expression, bindings=bindings)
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


def lexical_nodes(node: AST) -> Iterator[AST]:
    for child in iter_child_nodes(node):
        yield child
        if not isinstance(
            child,
            ClassDef | FunctionDef | AsyncFunctionDef | Lambda,
        ):
            yield from lexical_nodes(child)


type Scope = FrozenOrderedDict[str, str]


def type_parameters(node: AST) -> Iterator[tuple[str, str]]:
    if isinstance(node, ClassDef | FunctionDef | AsyncFunctionDef):
        yield from (
            (parameter.name, "")
            for parameter in node.type_params
            if isinstance(parameter, TypeVar | ParamSpec | TypeVarTuple)
        )


def parameter_bindings(
    node: AST,
    *,
    visible: Bindings,
) -> Iterator[tuple[str, str]]:
    if isinstance(node, FUNCTIONS):
        yield from (
            (child.arg, regex_annotation(child.annotation, bindings=visible))
            for child in walk(node.args)
            if isinstance(child, arg)
        )


def bound(scope: tuple[Scope, Scope], child: AST) -> tuple[Scope, Scope]:
    declared, visible = scope
    binding = FrozenOrderedDict(
        (name, value if declared.get(name, value) == value else "")
        for name, value in assignments(child, bindings=visible)
    )
    return declared | binding, visible | binding


def scoped_bindings(node: AST, *, outer: Bindings) -> Bindings:
    nodes = FrozenList(lexical_nodes(node))
    declared = FrozenOrderedDict((
        *chain.from_iterable(map(declarations, nodes)),
        *type_parameters(node),
    ))
    visible = FrozenOrderedDict.of(outer) | declared
    parameters = FrozenOrderedDict(parameter_bindings(node, visible=visible))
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
    if (
        isinstance(node, Subscript)
        and node not in annotations
        and not isinstance(node.slice, Slice)
        and type_application(node, kinds=kinds) is None
        and regex_value(node.value, bindings=scoped) != "match"
    ):
        yield node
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
