import builtins
from ast import (
    AST,
    AsyncFunctionDef,
    Attribute,
    ClassDef,
    ExceptHandler,
    FunctionDef,
    Import,
    ImportFrom,
    MatchAs,
    MatchStar,
    Module,
    Name,
    Store,
    arg,
    parse,
    walk,
)
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import RULES
from checks.base.imports import source
from checks.base.items import UNNAMED
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)

from standards_python.rules import collections_imports
from standards_python.rules.catalog import IMPORT_THE_NAME
from standards_python.rules.data_index import imported_module
from standards_python.rules.source import Finding, dotted

BUILTIN_LOOKALIKES: Final = FrozenOrderedSet("Set")
LIVE_SLOTS: Final = FrozenOrderedSet(
    "os.environ",
    "sys.argv",
    "sys.path",
    "sys.stderr",
    "sys.stdin",
    "sys.stdout",
)


def plain_modules(
    statement: Import,
    *,
    owned: OrderedSet[str],
) -> Iterator[tuple[str, str]]:
    for alias in statement.names:
        local, module = imported_module(alias)
        top, _, _ = module.partition(".")
        if top in owned:
            yield local, module


def module_names(
    tree: Module,
    *,
    owned: OrderedSet[str],
) -> OrderedMapping[str, str]:
    return FrozenOrderedDict.of_pairs(
        bound
        for node in walk(tree)
        if isinstance(node, Import)
        for bound in plain_modules(node, owned=owned)
    )


def reach(node: Attribute, *, module: str) -> Finding:
    return Finding(
        item=UNNAMED,
        line=node.lineno,
        column=node.col_offset,
        code=RULES,
        message=(
            f"`{module}.{node.attr}` reaches `{node.attr}` through its module;"
            f" fix: `from {module} import {node.attr}`"
        ),
        scope=IMPORT_THE_NAME,
    )


def prefixes(module: str) -> Iterator[str]:
    parts = module.split(".")
    yield from (".".join(parts[:end]) for end in range(1, len(parts) + 1))


def reached_module(
    node: Attribute,
    *,
    names: OrderedMapping[str, str],
    modules: OrderedSet[str],
) -> str | None:
    base, _, rest = (dotted(node.value) or "").partition(".")
    match names.get(base):
        case str() as module:
            found = f"{module}.{rest}" if rest else module
            return found if found in modules else None
        case _:
            return None


def bound_names(node: AST) -> Iterator[str]:
    match node:
        case Name(id=name, ctx=Store()):
            yield name
        case (
            FunctionDef(name=name)
            | AsyncFunctionDef(name=name)
            | ClassDef(name=name)
            | arg(arg=name)
            | ExceptHandler(name=str() as name)
            | MatchAs(name=str() as name)
            | MatchStar(name=str() as name)
        ):
            yield name
        case Import(names=aliases):
            yield from (local for local, _ in map(imported_module, aliases))
        case ImportFrom(names=aliases):
            yield from (alias.asname or alias.name for alias in aliases)
        case _:
            pass


def module_reached(
    tree: Module,
    *,
    names: OrderedMapping[str, str],
    modules: OrderedSet[str],
) -> Iterator[tuple[Attribute, str]]:
    for node in walk(tree):
        match node:
            case Attribute(attr=attribute) if (
                (module := reached_module(node, names=names, modules=modules))
                is not None
                and (name := f"{module}.{attribute}") not in LIVE_SLOTS
                and name not in modules
            ):
                yield node, module
            case _:
                pass


def clashing(
    tree: Module,
    *,
    reached: Iterable[tuple[Attribute, str]],
) -> FrozenOrderedSet[str]:
    attributes = FrozenList.of(
        attribute
        for attribute, _ in FrozenOrderedSet.of(
            (node.attr, module) for node, module in reached
        )
    )
    return FrozenOrderedSet(
        *BUILTIN_LOOKALIKES,
        *(name for node in walk(tree) for name in bound_names(node)),
        *(name for name in attributes if attributes.count(name) > 1),
    )


def reaches(
    tree: Module,
    *,
    names: OrderedMapping[str, str],
    modules: OrderedSet[str],
) -> Iterator[Finding]:
    reached = FrozenList.of(module_reached(tree, names=names, modules=modules))
    clashes = clashing(tree, reached=reached)
    yield from (
        reach(node, module=module)
        for node, module in reached
        if node.attr not in clashes and not hasattr(builtins, node.attr)
    )


def import_prefixes(node: AST) -> Iterator[str]:
    match node:
        case Import():
            yield from (
                prefix
                for alias in node.names
                for prefix in prefixes(alias.name)
            )
        case _:
            pass


def module_findings(
    path: PurePosixPath,
    *,
    text: str,
    owned: OrderedSet[str],
) -> Iterator[Finding]:
    tree = parse(text, filename=path.as_posix())
    names = module_names(tree, owned=owned)
    known = FrozenOrderedSet(
        *(prefix for module in names.values() for prefix in prefixes(module)),
        *(prefix for node in walk(tree) for prefix in import_prefixes(node)),
    )
    yield from reaches(tree, names=names, modules=known)
    yield from collections_imports.findings(tree)


def package_of(path: PurePosixPath) -> str:
    return source(path).module.top()


def import_findings(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    standard: Iterable[str],
) -> Iterator[tuple[PurePosixPath, Finding]]:
    owned = FrozenOrderedSet(*standard, *map(package_of, sources))
    return (
        (path, finding)
        for path, text in sources.items()
        for finding in module_findings(path, text=text, owned=owned)
    )
