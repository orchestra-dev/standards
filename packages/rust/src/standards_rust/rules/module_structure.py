from enum import StrEnum, auto
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.comments import ParseStatus, Source
from std.collections import FrozenList, FrozenOrderedSet
from std.record import record, stateful
from tree_sitter import Node
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_rust.rules.sources import (
    ATTRIBUTES,
    RUST_COMMENTS,
    SyntaxNode,
    is_inline_test_module,
    is_test_only,
    named_children,
    node_text,
    outer_attributes,
    rust_attribute,
    rust_source,
)
from standards_rust.rules.use_paths import path_of, rust_imports

type ModulePath = FrozenList[str]

CONFIGURATION: Final = FrozenOrderedSet("cfg", "cfg_attr", "path")
INERT_ATTRIBUTES: Final = FrozenOrderedSet(
    "doc",
    "allow",
    "warn",
    "deny",
    "forbid",
    "expect",
    "deprecated",
    "must_use",
    "derive",
    "feature",
    "no_main",
    "no_std",
    "recursion_limit",
    "type_length_limit",
)
GLOB: Final = "*"


class Visibility(StrEnum):
    PRIVATE = auto()
    PUBLIC = auto()
    RESTRICTED = auto()


class Coverage(StrEnum):
    COMPLETE = auto()
    CONDITIONAL = auto()
    GENERATED = auto()


@final
@stateful
class Module:
    root: PurePosixPath
    file: PurePosixPath
    path: ModulePath
    body: SyntaxNode
    directory: PurePosixPath
    visibility: Visibility = Visibility.PUBLIC
    coverage: Coverage = Coverage.COMPLETE


@final
@record
class Import:
    name: str
    source: str
    visibility: Visibility


def visibility(item: SyntaxNode) -> Visibility:
    modifier = next(
        (
            child
            for child in item.named_children
            if child.type == "visibility_modifier"
        ),
        None,
    )
    if modifier is None:
        return Visibility.PRIVATE
    return (
        Visibility.PUBLIC
        if node_text(modifier) == "pub"
        else Visibility.RESTRICTED
    )


def attributes(item: SyntaxNode) -> Iterator[SyntaxNode]:
    return (node for node in outer_attributes(item) if node.type in ATTRIBUTES)


def inner_attributes(body: SyntaxNode) -> Iterator[SyntaxNode]:
    return (
        node
        for node in body.named_children
        if node.type == "inner_attribute_item"
    )


def test_attribute(node: SyntaxNode) -> bool:
    return is_test_only(node) or rust_attribute(node).name in {"test", "bench"}


def production_item(item: SyntaxNode) -> bool:
    decorations = attributes(item)
    return (
        item.type not in (ATTRIBUTES | RUST_COMMENTS)
        and not is_inline_test_module(item)
        and not any(map(test_attribute, decorations))
    )


def items(body: SyntaxNode) -> Iterator[SyntaxNode]:
    return filter(production_item, body.named_children)


def coverage(nodes: Iterable[SyntaxNode]) -> Coverage:
    names = FrozenOrderedSet.of(
        attribute.name
        for node in nodes
        if (attribute := rust_attribute(node)).name != "cfg"
        or "".join(attribute.arguments.split()) != "(not(doctest))"
    )
    if any(name in CONFIGURATION for name in names):
        return Coverage.CONDITIONAL
    if any(name not in INERT_ATTRIBUTES for name in names):
        return Coverage.GENERATED
    return Coverage.COMPLETE


def module_coverage(module: Module) -> Coverage:
    return (
        coverage(inner_attributes(module.body))
        if module.coverage is Coverage.COMPLETE
        else module.coverage
    )


def interface_coverage(module: Module) -> Coverage:
    if module.coverage is not Coverage.COMPLETE:
        return module.coverage
    if any(
        item.type in {"macro_invocation", "expression_statement"}
        for item in items(module.body)
    ):
        return Coverage.GENERATED
    return coverage(inner_attributes(module.body))


def absolute_scope(node: SyntaxNode) -> bool:
    return (
        node.type
        in {
            "scoped_identifier",
            "scoped_use_list",
            "use_wildcard",
        }
        and (first := next(iter(node.children), None)) is not None
        and first.type == "::"
    )


def import_paths(item: SyntaxNode) -> Iterator[tuple[str, str]]:
    offsets = FrozenList.of(
        node.start_byte - item.start_byte
        for node in named_children(item)
        if absolute_scope(node)
    )
    if not offsets:
        yield from rust_imports(item)
        return
    data = item.text or b""
    marker = "_" * (data.count(b"_") + 1) + "extern"
    rewritten = marker.encode().join(
        data[start:end] for start, end in pairwise((0, *offsets, len(data)))
    )
    match rust_source(rewritten.decode()).syntax:
        case Node(named_children=[first, *_]):
            yield from (
                (name, target.removeprefix(marker))
                for name, target in rust_imports(first)
            )
        case _:
            return


def imports(item: SyntaxNode) -> Iterator[Import]:
    access = visibility(item)
    if item.type == "use_declaration" and access is not Visibility.PRIVATE:
        yield from (
            Import(name=name, source=source, visibility=access)
            for name, source in import_paths(item)
            if name == GLOB or (name != "_" and name.isidentifier())
        )


def standalone(
    file: PurePosixPath,
    sources: OrderedMapping[PurePosixPath, Source],
) -> SyntaxNode | None:
    match sources.get(file):
        case Source(parse_status=ParseStatus.COMPLETE, syntax=Node() as syntax):
            return syntax
        case _:
            return None


def root_modules(
    roots: OrderedSequence[PurePosixPath],
    *,
    sources: OrderedMapping[PurePosixPath, Source],
) -> Iterator[Module]:
    for root in roots:
        if body := standalone(root, sources):
            yield from descendants(
                Module(
                    root=root,
                    file=root,
                    path=FrozenList(),
                    body=body,
                    directory=root.parent,
                ),
                sources=sources,
            )


def descendants(
    module: Module,
    *,
    sources: OrderedMapping[PurePosixPath, Source],
) -> Iterator[Module]:
    inner = inner_attributes(module.body)
    if any(map(is_test_only, inner)):
        return
    yield module
    for item in items(module.body):
        if item.type != "mod_item":
            continue
        if child := child_module(item, parent=module, sources=sources):
            yield from descendants(child, sources=sources)


def child_module(
    item: SyntaxNode,
    *,
    parent: Module,
    sources: OrderedMapping[PurePosixPath, Source],
) -> Module | None:
    name_node = item.child_by_field_name("name")
    if name_node is None:
        return None
    attrs = FrozenList.of(attributes(item))
    if any(rust_attribute(node).name in {"path", "cfg_attr"} for node in attrs):
        return None
    name = path_of(name_node)
    location = child_body(
        item, directory=parent.directory / name, sources=sources
    )
    if location is None:
        return None
    file, body = location
    inherited = module_coverage(parent)
    return Module(
        root=parent.root,
        file=file or parent.file,
        path=FrozenList(*parent.path, name),
        body=body,
        directory=parent.directory / name,
        visibility=visibility(item),
        coverage=coverage(attrs)
        if inherited is Coverage.COMPLETE
        else inherited,
    )


def child_body(
    item: SyntaxNode,
    *,
    directory: PurePosixPath,
    sources: OrderedMapping[PurePosixPath, Source],
) -> tuple[PurePosixPath | None, SyntaxNode] | None:
    body = item.child_by_field_name("body")
    if body is not None:
        return None, body
    conventional = directory.parent / f"{directory.name}.rs"
    match FrozenList.of(
        file for file in (conventional, directory / "mod.rs") if file in sources
    ):
        case [file] if (syntax := standalone(file, sources)) is not None:
            return file, syntax
        case _:
            return None


def local_path(source: str, module: ModulePath) -> ModulePath | None:
    match parts := FrozenList.of(source.split("::")):
        case ["", *_]:
            return None
        case ["crate", *tail]:
            return FrozenList.of(tail)
        case ["self", *tail]:
            return FrozenList(*module, *tail)
        case ["super", *tail] if module:
            return (
                local_path("::".join(tail), module[:-1])
                if tail[:1] == ["super"]
                else FrozenList(*module[:-1], *tail)
            )
        case ["super", *_]:
            return None
        case _:
            return FrozenList(*module, *parts)
