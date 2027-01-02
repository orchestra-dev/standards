from ast import (
    AST,
    AsyncFunctionDef,
    ClassDef,
    FunctionDef,
    Import,
    ImportFrom,
    parse,
    walk,
)
from pathlib import PurePosixPath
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
lazy from checks.base import ast_grep

from standards_python.rules.data_index import (
    Bindings,
    imported_module,
    reference,
)
from standards_python.rules.module_reach import package_of
from standards_python.rules.source import dotted
from standards_python.rules.vendor_calls import top_of
from standards_python.rules.vendor_literals import (
    resolved_nodes,
    source_position,
)
lazy from standards_python.rules.pyproject import ProjectRole

type Hooks = OrderedMapping[str, OrderedSet[str]]

OWN_HOOK_BASE: Final = "own-hook-base"
STRUCTURAL_INHERITANCE: Final = "structural-inheritance"
TOO_FEW_PUBLIC_METHODS: Final = "too-few-public-methods"
FRAMEWORK_RULES: Final = FrozenOrderedSet(
    STRUCTURAL_INHERITANCE, TOO_FEW_PUBLIC_METHODS
)
WIDGET_HOOKS: Final = FrozenOrderedDict.of({
    "PySide6.QtWidgets.QWidget": FrozenOrderedSet[str](
        "closeEvent",
        "mouseMoveEvent",
        "mousePressEvent",
        "mouseReleaseEvent",
        "paintEvent",
    ),
    "PySide6.QtWidgets.QStyledItemDelegate": FrozenOrderedSet[str](
        "paint", "sizeHint"
    ),
})
RUNTIME_HOOKS: Final = WIDGET_HOOKS | FrozenOrderedDict.of({
    "selectors.DefaultSelector": FrozenOrderedSet[str]("select"),
    "asyncio.SelectorEventLoop": FrozenOrderedSet[str](
        "time", "shutdown_default_executor"
    ),
    "concurrent.futures.ThreadPoolExecutor": FrozenOrderedSet[str]("submit"),
})


HOOK_PACKAGES: Final = FrozenOrderedSet(
    "typing", "typing_extensions", *map(top_of, RUNTIME_HOOKS)
)


def shadowed(files: Iterable[PurePosixPath]) -> Iterator[str]:
    owned = FrozenOrderedSet.of(map(package_of, files))
    return (name for name in HOOK_PACKAGES if name in owned)


def approved(
    files: Iterable[PurePosixPath],
    *,
    role: ProjectRole | None,
) -> Hooks:
    local = FrozenOrderedSet.of(shadowed(files))
    if "typing" in local or "typing_extensions" in local:
        return FrozenOrderedDict()
    known = RUNTIME_HOOKS if role == "runtime" else WIDGET_HOOKS
    return FrozenOrderedDict[str, OrderedSet[str]].of_pairs(
        (name, methods)
        for name, methods in known.items()
        if top_of(name) not in local
    )


def own_names(node: AST, *, package: str) -> Iterator[str]:
    match node:
        case ImportFrom(level=level, names=names) if level > 0:
            yield from (alias.asname or alias.name for alias in names)
        case ImportFrom(module=str() as module, names=names) if (
            top_of(module) == package
        ):
            yield from (alias.asname or alias.name for alias in names)
        case Import(names=names):
            yield from (
                local
                for local, module in map(imported_module, names)
                if top_of(module) == package
            )
        case _:
            pass


def own_bases(path: PurePosixPath, *, text: str) -> OrderedSet[tuple[int, int]]:
    tree = parse(text, filename=path.as_posix())
    package = package_of(path)
    owned = FrozenOrderedSet.of(
        name for node in walk(tree) for name in own_names(node, package=package)
    )
    return FrozenOrderedSet.of(
        (base.lineno, base.col_offset)
        for node in walk(tree)
        if isinstance(node, ClassDef)
        for base in node.bases
        if top_of(dotted(base) or "") in owned
    )


def from_own_package(
    matched: OrderedSequence[ast_grep.Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[ast_grep.Match]:
    hooked = FrozenOrderedSet.of(
        match.path for match in matched if match.rule == OWN_HOOK_BASE
    )
    owned = FrozenOrderedDict.of_pairs(
        (
            path,
            own_bases(path, text=sources.get(path, "")),
        )
        for path in hooked
    )
    return (
        match
        for match in matched
        if match.rule != OWN_HOOK_BASE
        or (match.line, match.column) in owned.get(match.path, ())
    )


def has_override(
    node: FunctionDef | AsyncFunctionDef,
    *,
    bindings: Bindings,
) -> bool:
    match node.decorator_list:
        case [marker]:
            return reference(marker, bindings=bindings) in {
                "typing.override",
                "typing_extensions.override",
            }
        case _:
            return False


def fills_hooks(node: ClassDef, *, bindings: Bindings, bases: Hooks) -> bool:
    match node:
        case ClassDef(bases=[base], keywords=[], decorator_list=[marker]):
            if reference(marker, bindings=bindings) != "typing.final":
                return False
        case _:
            return False
    origin = reference(base, bindings=bindings)
    hooks = bases.get(origin, ())
    methods = FrozenList.of(
        member
        for member in node.body
        if isinstance(member, FunctionDef | AsyncFunctionDef)
    )
    return (
        len(methods) == len(node.body)
        and any(method.name in hooks for method in methods)
        and all(
            method.name == "__init__"
            or (
                method.name.startswith("_") and not method.name.startswith("__")
            )
            or (
                method.name in hooks
                and has_override(method, bindings=bindings)
                and (
                    origin not in WIDGET_HOOKS
                    or isinstance(method, FunctionDef)
                )
            )
            for method in methods
        )
    )


def framework_headers(
    path: PurePosixPath,
    *,
    text: str,
    bases: Hooks,
) -> Iterator[tuple[tuple[int, int], tuple[int, int]]]:
    tree = parse(text, filename=path.as_posix())
    lines = FrozenList.of(text.encode().splitlines())
    for node, bindings in resolved_nodes(tree, bindings=FrozenOrderedDict()):
        match node:
            case ClassDef(bases=[base]) if fills_hooks(
                node, bindings=bindings, bases=bases
            ):
                yield (
                    source_position(node.lineno, node.col_offset, lines=lines),
                    source_position(base.lineno, base.col_offset, lines=lines),
                )
            case _:
                pass


def reported(
    matched: OrderedSequence[ast_grep.Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
    bases: Hooks,
) -> Iterator[ast_grep.Match]:
    paths = FrozenOrderedSet.of(
        match.path for match in matched if match.rule in FRAMEWORK_RULES
    )
    headers = FrozenOrderedDict.of_pairs(
        (path, FrozenList.of(framework_headers(path, text=text, bases=bases)))
        for path, text in sources.items()
        if path in paths
    )
    return (
        match
        for match in matched
        if match.rule not in FRAMEWORK_RULES
        or not any(
            start <= (match.line, match.column) <= end
            for start, end in headers.get(match.path, ())
        )
    )
