from typing import Final, final
lazy from collections.abc import Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_rust.rules.policy import arguments, function
from standards_rust.rules.sources import (
    RUST_COMMENTS,
    SiblingDirection,
    named_children,
    node_text,
    siblings,
)
from standards_rust.rules.use_paths import path_of, rust_imports
lazy from standards_rust.rules.sources import SyntaxNode

SERIALIZER: Final = FrozenOrderedSet((
    "serde::Serializer",
    "serde::ser::Serializer",
))
DESERIALIZER: Final = FrozenOrderedSet((
    "serde::Deserializer",
    "serde::de::Deserializer",
))
SERIALIZE: Final = FrozenOrderedSet((
    "serde::Serialize",
    "serde::ser::Serialize",
))
DESERIALIZE: Final = FrozenOrderedSet((
    "serde::Deserialize",
    "serde::de::Deserialize",
))
SCOPES: Final = FrozenOrderedSet(("block", "declaration_list", "source_file"))
PATH_ITEMS: Final = FrozenOrderedSet((
    "enum_item",
    "mod_item",
    "struct_item",
    "trait_item",
    "type_item",
))


@final
@record
class CodecParameter:
    name: str
    type_name: str
    trait: str


def children(node: SyntaxNode | None) -> OrderedSequence[SyntaxNode]:
    return (
        FrozenList(
            child
            for child in node.named_children
            if child.type not in RUST_COMMENTS
        )
        if node is not None
        else FrozenList()
    )


def call_arguments(node: SyntaxNode) -> OrderedSequence[SyntaxNode]:
    return FrozenList(
        arg for arg in arguments(node) if arg.type not in RUST_COMMENTS
    )


def scopes(node: SyntaxNode) -> Iterator[SyntaxNode]:
    parent = node.parent
    if parent is None:
        return
    if parent.type in SCOPES:
        yield parent
    owner = parent.parent
    if (
        parent.type != "declaration_list"
        or owner is None
        or owner.type != "mod_item"
    ):
        yield from scopes(parent)


def scope_paths(node: SyntaxNode) -> Iterator[tuple[str, str]]:
    for child in node.named_children:
        if child.type == "use_declaration":
            yield from rust_imports(child)
        elif child.type in PATH_ITEMS and (
            name := child.child_by_field_name("name")
        ):
            yield node_text(name), ""


def bindings(node: SyntaxNode) -> OrderedMapping[str, str]:
    enclosing = FrozenList(scopes(node))
    return FrozenOrderedDict(
        pair for scope in reversed(enclosing) for pair in scope_paths(scope)
    )


def head(node: SyntaxNode) -> SyntaxNode:
    return (
        node.child_by_field_name("type") or node
        if node.type == "generic_type"
        else node
    )


def bound_name(node: SyntaxNode, *, names: OrderedMapping[str, str]) -> str:
    spelling = path_of(head(node))
    return imported_path(spelling, names=names)


def imported_path(spelling: str, *, names: OrderedMapping[str, str]) -> str:
    base, separator, tail = spelling.partition("::")
    return f"{names.get(base, base)}{separator}{tail}"


def bound_parts(node: SyntaxNode) -> Iterator[tuple[str, SyntaxNode]]:
    for parameter in children(node.child_by_field_name("type_parameters")):
        name = parameter.child_by_field_name("name")
        if name is not None:
            yield from (
                (node_text(name), bound)
                for bound in children(parameter.child_by_field_name("bounds"))
            )
    for part in node.named_children:
        if part.type == "where_clause":
            yield from (
                (path_of(subject), bound)
                for clause in children(part)
                if (subject := clause.child_by_field_name("left")) is not None
                for bound in children(clause.child_by_field_name("bounds"))
            )


def codec_trait(
    parameter: SyntaxNode,
    *,
    bounds: OrderedMapping[str, str],
    names: OrderedMapping[str, str],
) -> str:
    if parameter.type == "abstract_type":
        trait = parameter.child_by_field_name("trait")
        return bound_name(trait, names=names) if trait is not None else ""
    return bounds.get(path_of(parameter), "")


def codec_parameters(node: SyntaxNode) -> Iterator[CodecParameter]:
    names = bindings(node)
    bounds = FrozenOrderedDict(
        (name, trait_path)
        for name, trait in bound_parts(node)
        if (trait_path := bound_name(trait, names=names))
        in {*SERIALIZER, *DESERIALIZER}
    )
    for param in children(node.child_by_field_name("parameters")):
        name = param.child_by_field_name("pattern")
        parameter = param.child_by_field_name("type")
        if (
            name is None
            or name.type != "identifier"
            or parameter is None
            or (trait := codec_trait(parameter, bounds=bounds, names=names))
            not in {*SERIALIZER, *DESERIALIZER}
        ):
            continue
        yield CodecParameter(
            name=node_text(name),
            type_name=path_of(parameter),
            trait=trait,
        )


def introduces(node: SyntaxNode, *, name: str) -> bool:
    pattern = node.child_by_field_name("pattern")
    return (
        node.type == "let_declaration"
        and pattern is not None
        and any(
            part.type == "identifier" and node_text(part) == name
            for part in named_children(pattern)
        )
    )


def unshadowed(node: SyntaxNode, parameter: CodecParameter) -> bool:
    match node.parent:
        case None:
            return True
        case parent:
            earlier = siblings(node, direction=SiblingDirection.EARLIER)
            return parent.type == "function_item" or (
                not any(
                    introduces(sibling, name=parameter.name)
                    for sibling in earlier
                )
                and unshadowed(parent, parameter)
            )


def codec_value_type(
    call: SyntaxNode,
    *,
    operation: str,
    names: OrderedMapping[str, str],
) -> SyntaxNode | None:
    callee = function(call)
    if callee is None or callee.type != "scoped_identifier":
        return None
    match (
        callee.child_by_field_name("name"),
        callee.child_by_field_name("path"),
    ):
        case (name, receiver) if (
            name is not None
            and receiver is not None
            and node_text(name) == operation
        ):
            pass
        case _:
            return None
    traits = DESERIALIZE if operation == "deserialize" else SERIALIZE
    match children(receiver):
        case (qualified,) if qualified.type == "qualified_type":
            trait = qualified.child_by_field_name("alias")
            return (
                qualified.child_by_field_name("type")
                if trait is not None
                and bound_name(trait, names=names) in traits
                else None
            )
        case _:
            if not any(path in traits for path in names.values()):
                return None
            if receiver.type == "bracketed_type":
                parts = children(receiver)
                return next(iter(parts), None)
            return receiver
