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
lazy from collections.abc import Iterator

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

OWN_HOOK_BASE: Final = "own-hook-base"
STRUCTURAL_INHERITANCE: Final = "structural-inheritance"
TOO_FEW_PUBLIC_METHODS: Final = "too-few-public-methods"
FRAMEWORK_RULES: Final = FrozenOrderedSet((
    STRUCTURAL_INHERITANCE,
    TOO_FEW_PUBLIC_METHODS,
))
FRAMEWORK_HOOKS: Final = FrozenOrderedDict.of({
    "selectors.DefaultSelector": FrozenOrderedSet(("select",)),
    "asyncio.SelectorEventLoop": FrozenOrderedSet((
        "time",
        "shutdown_default_executor",
    )),
    "concurrent.futures.ThreadPoolExecutor": FrozenOrderedSet(("submit",)),
})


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
    owned = FrozenOrderedSet(
        name for node in walk(tree) for name in own_names(node, package=package)
    )
    return FrozenOrderedSet(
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
    hooked = FrozenOrderedSet(
        match.path for match in matched if match.rule == OWN_HOOK_BASE
    )
    owned = FrozenOrderedDict(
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
    return any(
        reference(decorator, bindings=bindings)
        in {"typing.override", "typing_extensions.override"}
        for decorator in node.decorator_list
    )


def fills_hooks(node: ClassDef, *, bindings: Bindings) -> bool:
    if (
        len(node.bases) != 1
        or node.keywords
        or not any(
            reference(decorator, bindings=bindings) == "typing.final"
            for decorator in node.decorator_list
        )
    ):
        return False
    hooks = FRAMEWORK_HOOKS.get(
        reference(next(iter(node.bases)), bindings=bindings), ()
    )
    methods = FrozenList(
        member
        for member in node.body
        if isinstance(member, FunctionDef | AsyncFunctionDef)
    )
    overrides = FrozenOrderedSet(
        method.name
        for method in methods
        if method.name in hooks and has_override(method, bindings=bindings)
    )
    return (
        bool(overrides)
        and len(methods) == len(node.body)
        and all(
            method.name in overrides
            or method.name == "__init__"
            or (
                method.name.startswith("_") and not method.name.startswith("__")
            )
            for method in methods
        )
    )


def framework_headers(
    path: PurePosixPath,
    *,
    text: str,
) -> Iterator[tuple[tuple[int, int], tuple[int, int]]]:
    tree = parse(text, filename=path.as_posix())
    lines = FrozenList(text.encode().splitlines())
    for node, bindings in resolved_nodes(tree, bindings=FrozenOrderedDict()):
        match node:
            case ClassDef(bases=[base]) if fills_hooks(node, bindings=bindings):
                yield (
                    source_position(node.lineno, node.col_offset, lines=lines),
                    source_position(base.lineno, base.col_offset, lines=lines),
                )
            case _:
                pass


def runtime_findings(
    matched: OrderedSequence[ast_grep.Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[ast_grep.Match]:
    paths = FrozenOrderedSet(
        match.path for match in matched if match.rule in FRAMEWORK_RULES
    )
    headers = FrozenOrderedDict(
        (path, FrozenList(framework_headers(path, text=text)))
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
