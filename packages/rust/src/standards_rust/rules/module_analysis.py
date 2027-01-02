from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterator

from checks.base.comments import ParseStatus
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from checks.base.comments import Source
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_rust.rules.module_structure import (
    GLOB,
    Coverage,
    Visibility,
    attributes,
    coverage,
    import_paths,
    imports,
    interface_coverage,
    items,
    local_path,
    module_coverage,
    root_modules,
    visibility,
)
from standards_rust.rules.rust_paths import RustPath, rust_path
from standards_rust.rules.sources import named_children
from standards_rust.rules.use_paths import path_of
lazy from standards_rust.rules.module_structure import (
    Import,
    Module,
    ModulePath,
)
lazy from standards_rust.rules.sources import SyntaxNode

PRELUDES: Final = FrozenOrderedSet("prelude", "preludes")

type Modules = OrderedMapping[ModulePath, Module]


@final
@record
class Flattening:
    path: PurePosixPath
    line: int
    root: PurePosixPath
    module: RustPath
    children: FrozenList[RustPath]
    leaves: int
    globs: int


@final
@record
class Restricted:
    owner: RustPath


@final
@record
class Alternatives:
    parent: RustPath | None = None
    direct: RustPath | Restricted | None = None


@final
@record
class Forwarding:
    path: PurePosixPath
    line: int
    root: PurePosixPath
    consumer: RustPath
    target: RustPath
    visibility: Visibility
    alternatives: Alternatives


@final
@record
class ModuleReport:
    files: int
    flattening: FrozenList[Flattening]
    forwarders: FrozenList[Forwarding]
    partial_files: FrozenList[PurePosixPath]
    unmapped_files: FrozenList[PurePosixPath]


def unconditional(item: SyntaxNode) -> bool:
    return coverage(attributes(item)) is Coverage.COMPLETE


def exports(module: Module) -> Iterator[Import]:
    for item in items(module.body):
        if unconditional(item):
            yield from imports(item)


def owner(
    leaf: Import,
    module: Module,
    *,
    modules: Modules,
) -> ModulePath | None:
    target = local_path(leaf.source, module.path)
    if target is None or target[: len(module.path)] != module.path:
        return None
    child = target[: len(module.path) + 1]
    if len(child) <= len(module.path):
        return None
    source = modules.get(child)
    return (
        child
        if source is not None and source.coverage is Coverage.COMPLETE
        else None
    )


def flattening(module: Module, modules: Modules) -> Iterator[Flattening]:
    leaves = FrozenOrderedSet.of(
        (child, leaf.name, local_path(leaf.source, module.path))
        for leaf in exports(module)
        if (child := owner(leaf, module, modules=modules)) is not None
    )
    children = FrozenOrderedSet.of(child for child, _, _ in leaves)
    if len(children) <= 1 or module.coverage is not Coverage.COMPLETE:
        return
    ordered = sorted(children)
    yield Flattening(
        path=module.file,
        line=module.body.start_point.row + 1,
        root=module.root,
        module=crate_path(module.path),
        children=FrozenList.of(map(crate_path, ordered)),
        leaves=len(leaves),
        globs=sum(name == GLOB for _, name, _ in leaves),
    )


def imported_name(module: Module) -> Import | None:
    if (
        not module.path
        or next(reversed(module.path)) in PRELUDES
        or interface_coverage(module) is not Coverage.COMPLETE
    ):
        return None
    match FrozenList.of(items(module.body)):
        case [item] if unconditional(item) and not any(
            node.type == "use_as_clause" for node in named_children(item)
        ):
            match FrozenList.of(imports(item)):
                case [leaf] if leaf.name != GLOB and (
                    leaf.source.endswith(f"::{leaf.name}")
                    or leaf.source == leaf.name
                ):
                    return leaf
                case _:
                    return None
        case _:
            return None


def named_item(item: SyntaxNode, name: str) -> bool:
    identifier = item.child_by_field_name("name")
    return identifier is not None and path_of(identifier) == name


def private_owner(path: ModulePath, modules: Modules) -> RustPath | None:
    return next(
        (
            crate_path(prefix)
            for length in range(1, len(path) + 1)
            if (module := modules.get(prefix := path[:length])) is not None
            and module.visibility is not Visibility.PUBLIC
        ),
        None,
    )


def defines_public_name(origin: Module, name: str) -> bool:
    return any(
        named_item(item, name)
        and unconditional(item)
        and item.type != "mod_item"
        and visibility(item) is Visibility.PUBLIC
        for item in items(origin.body)
    )


def direct_path(
    target: ModulePath,
    *,
    origin: Module,
    modules: Modules,
) -> RustPath | Restricted | None:
    if (hidden := private_owner(origin.path, modules)) is not None:
        return Restricted(owner=hidden)
    if interface_coverage(origin) is not Coverage.COMPLETE:
        return None
    name = next(reversed(target))
    return crate_path(target) if defines_public_name(origin, name) else None


def available_name(parent: Module, name: str) -> bool:
    return all(
        not named_item(item, name)
        and (
            item.type != "use_declaration"
            or all(entry not in {name, GLOB} for entry, _ in import_paths(item))
        )
        for item in parent.body.named_children
    )


def parent_path(
    module: Module,
    leaf: Import,
    *,
    modules: Modules,
    origin: Module,
) -> RustPath | None:
    parent = modules.get(module.path[:-1])
    if (
        parent is None
        or module.visibility is not Visibility.PUBLIC
        or leaf.visibility is not Visibility.PUBLIC
        or interface_coverage(parent) is not Coverage.COMPLETE
        or module_coverage(origin) is not Coverage.COMPLETE
    ):
        return None
    can_move = (
        origin.path[: len(module.path)] != module.path
        and defines_public_name(origin, leaf.name)
        and available_name(parent, leaf.name)
    )
    return crate_path(FrozenList(*parent.path, leaf.name)) if can_move else None


def crate_path(path: ModulePath) -> RustPath:
    return RustPath(segments=FrozenList("crate", *path))


def forwarding(module: Module, modules: Modules) -> Iterator[Forwarding]:
    leaf = imported_name(module)
    if leaf is None:
        return
    target = local_path(leaf.source, module.path)
    if target and (origin := modules.get(target[:-1])) is not None:
        destination = crate_path(target)
        alternatives = Alternatives(
            parent=parent_path(module, leaf, modules=modules, origin=origin),
            direct=direct_path(target, origin=origin, modules=modules),
        )
    else:
        destination = rust_path(leaf.source)
        alternatives = Alternatives()
    yield Forwarding(
        path=module.file,
        line=module.body.start_point.row + 1,
        root=module.root,
        consumer=crate_path(FrozenList(*module.path, leaf.name)),
        target=destination,
        visibility=leaf.visibility,
        alternatives=alternatives,
    )


def analyze_modules(
    sources: OrderedMapping[PurePosixPath, Source],
    *,
    roots: OrderedSequence[PurePosixPath],
) -> ModuleReport:
    found = FrozenList.of(root_modules(roots, sources=sources))
    files = FrozenOrderedSet.of(module.file for module in found)
    by_root = FrozenOrderedDict.of_pairs(
        (
            root,
            FrozenOrderedDict.of_pairs(
                (module.path, module) for module in found if module.root == root
            ),
        )
        for root in roots
    )
    partial = FrozenList.of(
        file
        for file, source in sources.items()
        if source.parse_status is ParseStatus.PARTIAL
    )
    return ModuleReport(
        files=len(sources),
        flattening=FrozenList.of(
            finding
            for module in found
            if (modules := by_root.get(module.root)) is not None
            for finding in flattening(module, modules)
        ),
        forwarders=FrozenList.of(
            finding
            for module in found
            if (modules := by_root.get(module.root)) is not None
            for finding in forwarding(module, modules)
        ),
        partial_files=partial,
        unmapped_files=FrozenList.of(
            file
            for file in sources
            if file not in files and file not in partial
        ),
    )
