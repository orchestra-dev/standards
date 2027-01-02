import re
from ast import (
    AsyncFunctionDef,
    Attribute,
    Call,
    ClassDef,
    Constant,
    FunctionDef,
    Import,
    ImportFrom,
    MatchClass,
    Name,
    Subscript,
    keyword,
    parse,
    walk,
)
from functools import partial
from pathlib import PurePosixPath
from typing import Final
lazy from ast import AST, expr, stmt
lazy from collections.abc import Iterable, Iterator

from checks.base.imports import resolve, source
from checks.base.modules import ModuleName, module_name
from librarian.core.closures import reachable
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.consumers import related
from std.record import record

from standards_python.rules.definitions import defined, special

SOURCE_FOLDER: Final = "src"
STAR: Final = "*"
DOTTED: Final = re.compile(r"[A-Za-z_]\w*(?:[.:]\w+)+")
ABSTRACT_BASES: Final = FrozenOrderedSet(
    "Enum", "Generic", "NamedTuple", "Protocol", "StrEnum", "TypedDict"
)

PYTEST_HOOK: Final = "pytest_"
BUILD_HOOKS: Final = FrozenOrderedSet(
    "build_editable",
    "build_sdist",
    "build_wheel",
    "get_requires_for_build_editable",
    "get_requires_for_build_sdist",
    "get_requires_for_build_wheel",
    "prepare_metadata_for_build_editable",
    "prepare_metadata_for_build_wheel",
)

type Method = FunctionDef | AsyncFunctionDef
type Definition = Method | ClassDef | stmt


@record
class Symbol:
    path: PurePosixPath
    name: str


@record
class Member:
    name: str


type Node = Symbol | Member


@record
class Unreached:
    path: PurePosixPath
    line: int
    name: str
    kind: str


@record
class Module:
    path: PurePosixPath
    body: FrozenList[stmt]
    names: OrderedSet[str]
    imports: OrderedMapping[str, FrozenOrderedSet[ModuleName]]


type Modules = OrderedMapping[ModuleName, PurePosixPath]


def module_source(path: PurePosixPath) -> PurePosixPath:
    parts = FrozenList.of(path.parts)
    if SOURCE_FOLDER not in parts:
        return path
    return PurePosixPath(*parts[parts.index(SOURCE_FOLDER) :])


def imported_names(
    node: AST,
    *,
    path: PurePosixPath,
) -> Iterator[tuple[str, ModuleName]]:
    match node:
        case Import(names=names):
            for item in names:
                target = module_name(item.name)
                if item.asname is not None:
                    yield item.asname, target
                else:
                    yield target.top(), module_name(target.top())
        case ImportFrom(names=names):
            module = resolve(node, origin=source(module_source(path)))
            for item in names:
                if item.name == STAR:
                    yield STAR, module
                else:
                    yield (
                        item.asname or item.name,
                        module.child(module_name(item.name)),
                    )
        case _:
            return


def outlined(path: PurePosixPath, *, text: str) -> Module:
    tree = parse(text)
    return Module(
        path=path,
        body=FrozenList.of(tree.body),
        names=FrozenOrderedSet.of(
            name for node in tree.body for name in defined(node)
        ),
        imports=(
            pair
            for node in walk(tree)
            for pair in imported_names(node, path=path)
        )
        ^ related(),
    )


def targeted(target: ModuleName, *, modules: Modules) -> Iterator[Symbol]:
    for size, name in enumerate(target.parts):
        path = modules.get(ModuleName(parts=target.parts[:size]))
        if path is not None:
            yield Symbol(path=path, name=name)


def chained(node: expr) -> tuple[str, FrozenList[str]] | None:
    match node:
        case Name(id=name):
            return name, FrozenList()
        case Attribute(value=value, attr=attribute):
            found = chained(value)
            if found is None:
                return None
            name, rest = found
            return name, FrozenList(*rest, attribute)
        case _:
            return None


def named(
    name: str,
    *,
    rest: FrozenList[str],
    module: Module,
    modules: Modules,
) -> Iterator[Node]:
    if name in module.names:
        yield Symbol(path=module.path, name=name)
    for target in module.imports.get(name, ()):
        yield from targeted(
            target.child(ModuleName(parts=rest)), modules=modules
        )
    if name not in module.names and name not in module.imports:
        yield Member(name=name)
        for starred in module.imports.get(STAR, ()):
            yield from targeted(
                starred.child(module_name(name)), modules=modules
            )


def mentioned(
    node: AST,
    *,
    module: Module,
    modules: Modules,
) -> Iterator[Node]:
    match node:
        case Name(id=name):
            yield from named(
                name, rest=FrozenList(), module=module, modules=modules
            )
        case Attribute(attr=attribute):
            yield Member(name=attribute)
            if (found := chained(node)) is not None:
                name, rest = found
                yield from named(
                    name, rest=rest, module=module, modules=modules
                )
        case keyword(arg=str(name)):
            yield Member(name=name)
        case MatchClass(kwd_attrs=names):
            yield from (Member(name=name) for name in names)
        case Constant(value=str(text)) if text.isidentifier():
            yield Member(name=text)
        case Constant(value=str(text)) if DOTTED.fullmatch(text):
            yield from targeted(
                module_name(text.replace(":", ".")), modules=modules
            )
        case _:
            return


def uses(
    nodes: Iterable[AST],
    *,
    module: Module,
    modules: Modules,
) -> Iterator[Node]:
    return (
        found
        for node in nodes
        for inner in walk(node)
        for found in mentioned(inner, module=module, modules=modules)
    )


def inherits_elsewhere(
    node: ClassDef,
    *,
    module: Module,
    modules: Modules,
) -> bool:
    def elsewhere(base: expr) -> bool:
        found = chained(base.value if isinstance(base, Subscript) else base)
        if found is None:
            return True
        name, rest = found
        if next(reversed((name, *rest))) in ABSTRACT_BASES:
            return False
        return not any(named(name, rest=rest, module=module, modules=modules))

    return any(map(elsewhere, node.bases))


def called_by_a_tool(name: str) -> bool:
    return (
        name == "_"
        or special(name)
        or name.startswith(PYTEST_HOOK)
        or name in BUILD_HOOKS
    )


def overrides(node: Method) -> bool:
    return any(
        isinstance(item, Name) and item.id == "override"
        for item in node.decorator_list
    )


def methods(node: ClassDef) -> Iterator[Method]:
    return (
        item
        for item in node.body
        if isinstance(item, (FunctionDef, AsyncFunctionDef))
    )


def called_by_name(
    node: ClassDef,
    *,
    module: Module,
    modules: Modules,
) -> FrozenList[Method]:
    if inherits_elsewhere(node, module=module, modules=modules):
        return FrozenList()
    return FrozenList.of(
        item
        for item in methods(node)
        if not called_by_a_tool(item.name) and not overrides(item)
    )


def registered(node: stmt, *, module: Module, modules: Modules) -> bool:
    def registers(item: expr) -> bool:
        called = item.func if isinstance(item, Call) else item
        match called:
            case Attribute(value=owner):
                found = chained(owner)
            case _:
                return False
        if found is None:
            return True
        name, rest = found
        if name in module.names:
            return True
        targets = module.imports.get(name, ())
        return any(
            any(targeted(full, modules=modules)) and full not in modules
            for target in targets
            for full in (target.child(ModuleName(parts=rest)),)
        )

    match node:
        case FunctionDef() | AsyncFunctionDef() | ClassDef():
            return any(map(registers, node.decorator_list))
        case _:
            return False


def links(module: Module, *, modules: Modules) -> Iterator[tuple[Node, Node]]:
    used = partial(uses, module=module, modules=modules)
    for node in module.body:
        names = FrozenList.of(defined(node))
        apart = (
            called_by_name(node, module=module, modules=modules)
            if isinstance(node, ClassDef)
            else FrozenList[Method]()
        )
        own = (
            (
                *node.decorator_list,
                *node.bases,
                *node.keywords,
                *(item for item in node.body if item not in apart),
            )
            if isinstance(node, ClassDef)
            else (node,)
        )
        for name in names:
            for found in used(own):
                yield Symbol(path=module.path, name=name), found
        for method in apart:
            for found in used((method,)):
                yield Member(name=method.name), found
    for name, targets in module.imports.items():
        for target in targets:
            for found in targeted(target, modules=modules):
                yield Symbol(path=module.path, name=name), found


def started(module: Module, *, modules: Modules) -> Iterator[Node]:
    for node in module.body:
        names = FrozenList.of(defined(node))
        if not names and not isinstance(node, (Import, ImportFrom)):
            yield from uses((node,), module=module, modules=modules)
        for name in names:
            if called_by_a_tool(name) or registered(
                node, module=module, modules=modules
            ):
                yield Symbol(path=module.path, name=name)


def first_line(node: stmt) -> int:
    match node:
        case FunctionDef() | AsyncFunctionDef() | ClassDef():
            return min((
                node.lineno,
                *(item.lineno for item in node.decorator_list),
            ))
        case _:
            return node.lineno


def kind_of(node: stmt) -> str:
    match node:
        case ClassDef():
            return "class"
        case FunctionDef() | AsyncFunctionDef():
            return "function"
        case _:
            return "variable"


def out_of_reach(
    module: Module,
    *,
    modules: Modules,
    reached: OrderedSet[Node],
) -> Iterator[Unreached]:
    for node in module.body:
        for name in defined(node):
            if Symbol(path=module.path, name=name) not in reached:
                yield Unreached(
                    path=module.path,
                    line=first_line(node),
                    name=name,
                    kind=kind_of(node),
                )
            elif isinstance(node, ClassDef):
                yield from (
                    Unreached(
                        path=module.path,
                        line=first_line(method),
                        name=method.name,
                        kind="method",
                    )
                    for method in called_by_name(
                        node, module=module, modules=modules
                    )
                    if Member(name=method.name) not in reached
                )


def unreached(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    own: OrderedSet[PurePosixPath],
    entered: Iterable[tuple[PurePosixPath, str]],
) -> FrozenList[Unreached]:
    outlines = FrozenList.of(
        outlined(path, text=text) for path, text in sources.items()
    )
    modules = FrozenOrderedDict.of_pairs(
        (source(module_source(item.path)).module, item.path)
        for item in outlines
    )
    edges = (
        pair
        for item in outlines
        if item.path in own
        for pair in links(item, modules=modules)
    ) ^ related()
    starts = FrozenOrderedSet[Node](
        *(Symbol(path=path, name=name) for path, name in entered),
        *(Member(name=name) for _, name in entered),
        *(
            found
            for item in outlines
            for found in (
                started(item, modules=modules)
                if item.path in own
                else uses(item.body, module=item, modules=modules)
            )
        ),
    )

    def following(node: Node) -> FrozenOrderedSet[Node]:
        return edges.get(node, FrozenOrderedSet[Node]())

    reached = FrozenOrderedSet.of(
        node for node, _ in reachable(starts, links=following)
    )
    return FrozenList.of(
        found
        for item in outlines
        if item.path in own
        for found in out_of_reach(item, modules=modules, reached=reached)
    )
