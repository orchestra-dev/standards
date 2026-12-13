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
lazy from collections.abc import Iterator, Mapping, Sequence

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)

type Bindings = Mapping[str, str]

TYPE_BUILTINS: Final = FrozenOrderedSet((
    "dict",
    "frozenset",
    "list",
    "set",
    "tuple",
    "type",
))
TYPE_ARGUMENT_BUILTINS: Final = TYPE_BUILTINS | FrozenOrderedSet((
    "bool",
    "bytes",
    "complex",
    "float",
    "int",
    "object",
    "str",
))
TYPE_MODULES: Final = FrozenOrderedSet((
    "builtins",
    "collections",
    "collections.abc",
    "contextlib",
    "std.collections",
    "types",
    "typing",
    "typing_extensions",
))
TYPE_REFERENCES: Final = FrozenOrderedSet((
    "class",
    "concurrent.futures.Future",
    "re.Match",
))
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
            builtin = "class" if name in TYPE_BUILTINS else ""
            return bindings.get(name, builtin)
        case Attribute(value=base, attr=attribute):
            return f"{reference(base, bindings=bindings)}.{attribute}"
        case Subscript(value=base):
            return (
                "class"
                if is_type_reference(reference(base, bindings=bindings))
                else ""
            )
        case _:
            return ""


def is_type_reference(name: str) -> bool:
    parent, _, _ = name.rpartition(".")
    return name in TYPE_REFERENCES or parent in TYPE_MODULES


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


def assigned_value(node: expr, *, bindings: Bindings) -> str:
    return (
        "class"
        if is_type_reference(reference(node, bindings=bindings))
        else regex_value(node, bindings=bindings)
    )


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
            yield node.name, "class"
        case TypeAlias():
            yield from bound_targets(node.name, value="class")
        case _:
            pass


def assignments(node: AST, *, bindings: Bindings) -> Iterator[tuple[str, str]]:
    match node:
        case FunctionDef(name=name) | AsyncFunctionDef(name=name):
            yield name, ""
        case Assign(targets=targets, value=expression):
            value = assigned_value(expression, bindings=bindings)
            yield from chain.from_iterable(
                bound_targets(target, value=value) for target in targets
            )
        case NamedExpr(target=target, value=expression):
            yield from bound_targets(
                target,
                value=assigned_value(expression, bindings=bindings),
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
            (parameter.name, "class")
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


def type_argument(node: expr, *, bindings: Bindings) -> bool:
    if isinstance(node, Tuple | List):
        return all(type_argument(item, bindings=bindings) for item in node.elts)
    if isinstance(node, BinOp) and isinstance(node.op, BitOr):
        return type_argument(node.left, bindings=bindings) and type_argument(
            node.right,
            bindings=bindings,
        )
    if isinstance(node, Subscript):
        return is_type_reference(reference(node.value, bindings=bindings))
    if isinstance(node, Name) and node.id not in bindings:
        return node.id in TYPE_ARGUMENT_BUILTINS
    name = reference(node, bindings=bindings)
    return is_type_reference(name) or imported_class(name)


def imported_class(name: str) -> bool:
    module, _, last = name.rpartition(".")
    return bool(module) and last[:1].isupper() and not last.isupper()


def imported_generic(node: Subscript, *, bindings: Bindings) -> bool:
    base = reference(node.value, bindings=bindings)
    return "." in base and not base.startswith(".")


def imported_type_application(node: Subscript, *, bindings: Bindings) -> bool:
    return imported_generic(node, bindings=bindings) and type_argument(
        node.slice,
        bindings=bindings,
    )


def imported_bases(node: AST, *, bindings: Bindings) -> Iterator[Subscript]:
    match node:
        case ClassDef(bases=bases):
            yield from (
                base
                for base in bases
                if isinstance(base, Subscript)
                and imported_generic(base, bindings=bindings)
            )
        case _:
            pass


def type_contexts(node: AST) -> Iterator[expr]:
    match node:
        case ClassDef():
            yield from node.bases
        case TypeAlias(value=value):
            yield value
        case Call(func=Subscript() as applied):
            yield applied
        case _:
            pass


def candidate(node: Subscript, *, bindings: Bindings) -> bool:
    if isinstance(node.slice, Slice):
        return False
    name = reference(node.value, bindings=bindings)
    return not (
        is_type_reference(name)
        or regex_value(node.value, bindings=bindings) == "match"
    )


def runtime_nodes(
    node: AST,
    *,
    bindings: Bindings,
    annotations: OrderedSet[AST],
) -> Iterator[Subscript]:
    scoped = (
        scoped_bindings(node, outer=bindings)
        if isinstance(node, (Module, *LEXICAL_SCOPES))
        else bindings
    )
    annotated = (
        annotations
        | FrozenOrderedSet(
            part
            for context in type_contexts(node)
            for part in walk(context)
            if isinstance(part, Subscript)
            and imported_type_application(part, bindings=scoped)
        )
        | FrozenOrderedSet(imported_bases(node, bindings=scoped))
    )
    if (
        isinstance(node, Subscript)
        and node not in annotated
        and candidate(node, bindings=scoped)
    ):
        yield node
    for child in iter_child_nodes(node):
        yield from runtime_nodes(child, bindings=scoped, annotations=annotated)


def subscriptions(
    tree: Module,
    *,
    annotations: Sequence[expr],
) -> Iterator[Subscript]:
    return runtime_nodes(
        tree,
        bindings=FrozenOrderedDict(),
        annotations=FrozenOrderedSet(
            node for annotation in annotations for node in walk(annotation)
        ),
    )
