from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.ast_grep import Match
from checks.base.exceptions import Issue, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from checks.base.comments import Source
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from standards_rust.rules.policy import function, method
from standards_rust.rules.serde_labels import label_issues
from standards_rust.rules.serde_paths import (
    DESERIALIZE,
    DESERIALIZER,
    SERIALIZE,
    SERIALIZER,
    bindings,
    bound_name,
    bound_parts,
    call_arguments,
    children,
    codec_parameters,
    codec_value_type,
    imported_path,
    scopes,
    unshadowed,
)
from standards_rust.rules.sources import (
    RUST_COMMENTS,
    attribute_of,
    named_children,
    node_text,
    outer_attributes,
    predicates,
    rust_source,
    rust_trees,
)
from standards_rust.rules.use_paths import path_of
lazy from standards_rust.rules.serde_paths import CodecParameter
lazy from standards_rust.rules.sources import SyntaxNode

BOOL_CODEC: Final = "serde-bool-codec"
CODEC_MESSAGE: Final = (
    "this Serde codec reads or writes a Boolean choice."
    " Derive a wire enum with named cases and update its readers and fixtures"
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(BOOL_CODEC): Guided(
        note="derive a wire enum with named cases and update its readers and fixtures",
        topic=Topic.TYPES,
    ),
})
BOOL: Final = FrozenOrderedSet((
    "bool",
    "core::primitive::bool",
    "std::primitive::bool",
))
INTO: Final = FrozenOrderedSet((
    "Into",
    "core::convert::Into",
    "std::convert::Into",
))
SERDE_BOOLEAN: Final = FrozenOrderedDict.of({
    "serialize_bool": SERIALIZER,
    "deserialize_bool": DESERIALIZER,
})
NESTED_CALLABLES: Final = FrozenOrderedSet((
    "closure_expression",
    "function_item",
    "impl_item",
    "mod_item",
))
BOOL_CONTAINERS: Final = FrozenOrderedSet((
    "array_type",
    "bracketed_type",
    "generic_type",
    "reference_type",
    "tuple_type",
    "type_arguments",
))


def carries_bool(node: SyntaxNode) -> bool:
    if node.type in BOOL_CONTAINERS:
        parameters = children(node)
        return any(map(carries_bool, parameters))
    return (
        node.type
        in {
            "primitive_type",
            "identifier",
            "scoped_identifier",
            "scoped_type_identifier",
        }
        and path_of(node) in BOOL
    )


def derive_traits(
    node: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
) -> Iterator[str]:
    for item in outer_attributes(node):
        if item.type != "attribute_item":
            continue
        attribute = attribute_of(item)
        match children(attribute):
            case (derive, arguments) if node_text(derive) == "derive":
                yield from (
                    imported_path(
                        "".join(
                            node_text(token)
                            for token in entry
                            if token.type not in RUST_COMMENTS
                        ).removeprefix("::"),
                        names=names,
                    )
                    for entry in predicates(arguments)
                )
            case _:
                pass


def transparent(item: SyntaxNode) -> bool:
    if item.type != "attribute_item":
        return False
    match children(attribute_of(item)):
        case (serde, arguments) if node_text(serde) == "serde":
            options = children(arguments)
            return FrozenList(map(node_text, options)) == ("transparent",)
        case _:
            return False


def transparent_bool(node: SyntaxNode) -> bool:
    body = node.child_by_field_name("body")
    if body is None or body.type != "ordered_field_declaration_list":
        return False
    match children(body):
        case (field,) if carries_bool(field):
            attributes = outer_attributes(node)
            return any(map(transparent, attributes))
        case _:
            return False


def sends_named_bool(
    value: SyntaxNode,
    *,
    call: SyntaxNode,
    names: OrderedMapping[str, str],
    traits: Iterable[str],
) -> bool:
    name = path_of(value)
    if not name or names.get(name, name):
        return False
    declaration = next(
        (
            item
            for scope in scopes(call)
            for item in scope.named_children
            if (declared := item.child_by_field_name("name")) is not None
            and node_text(declared) == name
        ),
        None,
    )
    if declaration is None:
        return False
    if declaration.type == "type_item":
        aliased = declaration.child_by_field_name("type")
        return aliased is not None and carries_bool(aliased)
    return (
        declaration.type == "struct_item"
        and transparent_bool(declaration)
        and any(
            trait in traits for trait in derive_traits(declaration, names=names)
        )
    )


def codec_calls(node: SyntaxNode) -> Iterator[SyntaxNode]:
    if node.type in NESTED_CALLABLES:
        return
    if node.type == "call_expression":
        yield node
    for child in node.named_children:
        yield from codec_calls(child)


def bool_operation(
    call: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
    parameter: CodecParameter,
) -> bool:
    match method(call):
        case operation, receiver if (
            receiver is not None and node_text(receiver) == parameter.name
        ):
            return parameter.trait in SERDE_BOOLEAN.get(operation, ())
        case _:
            pass
    callee = function(call)
    if callee is None or callee.type != "scoped_identifier":
        return False
    trait, _, operation = bound_name(callee, names=names).rpartition("::")
    return (
        trait in SERDE_BOOLEAN.get(operation, ())
        and parameter.trait in SERDE_BOOLEAN.get(operation, ())
        and argument_is(call, parameter=parameter, index=0)
    )


def argument_is(
    call: SyntaxNode,
    *,
    parameter: CodecParameter,
    index: int,
) -> bool:
    return any(
        arg.type == "identifier" and node_text(arg) == parameter.name
        for arg in call_arguments(call)[index : index + 1]
    )


def bool_codec_value(
    call: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
    parameter: CodecParameter,
) -> bool:
    reading = parameter.trait in DESERIALIZER
    operation = "deserialize" if reading else "serialize"
    value = codec_value_type(call, operation=operation, names=names)
    return (
        value is not None
        and argument_is(call, parameter=parameter, index=int(not reading))
        and (
            carries_bool(value)
            or sends_named_bool(
                value,
                call=call,
                names=names,
                traits=DESERIALIZE if reading else SERIALIZE,
            )
        )
    )


def serializes_surrogate(
    call: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
    parameter: CodecParameter,
) -> bool:
    if parameter.trait not in SERIALIZER or not argument_is(
        call, parameter=parameter, index=0
    ):
        return False
    match method(call):
        case "serialize", receiver if (
            receiver is not None and receiver.type == "call_expression"
        ):
            constructor = function(receiver)
            return constructor is not None and sends_named_bool(
                constructor, call=call, names=names, traits=SERIALIZE
            )
        case _:
            return False


def bool_converters(
    node: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
) -> Iterator[str]:
    into_bool = FrozenOrderedSet(
        name
        for name, trait in bound_parts(node)
        if bound_name(trait, names=names) in INTO and carries_bool(trait)
    )
    for param in children(node.child_by_field_name("parameters")):
        name = param.child_by_field_name("pattern")
        parameter = param.child_by_field_name("type")
        if (
            name is None
            or name.type != "identifier"
            or parameter is None
            or not any(
                path_of(part) in into_bool for part in named_children(parameter)
            )
        ):
            continue
        yield node_text(name)


def conversion_input(node: SyntaxNode) -> str:
    if node.type in {"parenthesized_expression", "unary_expression"}:
        match children(node):
            case (inner,):
                return conversion_input(inner)
            case _:
                return ""
    return node_text(node) if node.type == "identifier" else ""


def sends_bool_conversion(
    call: SyntaxNode,
    *,
    parameter: CodecParameter,
    converters: OrderedSet[str],
) -> bool:
    if (
        not converters
        or parameter.trait not in SERIALIZER
        or not argument_is(call, parameter=parameter, index=0)
    ):
        return False
    match method(call):
        case "serialize", receiver if (
            receiver is not None and receiver.type == "call_expression"
        ):
            match method(receiver):
                case "into", value if value is not None and not call_arguments(
                    receiver
                ):
                    return conversion_input(value) in converters
                case _:
                    return False
        case _:
            return False


def codecs_in(node: SyntaxNode) -> Iterator[SyntaxNode]:
    parameters = FrozenOrderedSet(codec_parameters(node))
    body = node.child_by_field_name("body")
    if not parameters or body is None:
        return
    names = bindings(body)
    converters = FrozenOrderedSet(bool_converters(node, names=names))
    yield from (
        call
        for call in codec_calls(body)
        if any(
            unshadowed(call, parameter)
            and (
                bool_operation(call, names=names, parameter=parameter)
                or bool_codec_value(call, names=names, parameter=parameter)
                or serializes_surrogate(call, names=names, parameter=parameter)
                or sends_bool_conversion(
                    call, parameter=parameter, converters=converters
                )
            )
            for parameter in parameters
        )
    )


def codec_issues(file: str, node: SyntaxNode) -> Iterator[Issue]:
    yield from (
        Issue(
            location=f"{file}:{call.start_point.row + 1}",
            rule=BOOL_CODEC,
            message=f"[{BOOL_CODEC}] {CODEC_MESSAGE}",
        )
        for call in codecs_in(node)
    )


def functions(
    sources: OrderedMapping[str, Source],
) -> Iterator[tuple[str, SyntaxNode]]:
    return (
        (file, node)
        for file, syntax in rust_trees(sources)
        for node in named_children(syntax)
        if node.type == "function_item"
    )


def codec_matches(
    texts: OrderedMapping[PurePosixPath, str],
) -> OrderedSequence[Match]:
    sources = FrozenOrderedDict(
        (path.as_posix(), rust_source(text)) for path, text in texts.items()
    )
    return FrozenList(
        Match(
            path=PurePosixPath(file),
            line=call.start_point.row + 1,
            column=call.start_point.column,
            rule=BOOL_CODEC,
            message=CODEC_MESSAGE,
            item=UNNAMED,
        )
        for file, node in functions(sources)
        for call in codecs_in(node)
    )


def serde_issues(
    sources: OrderedMapping[str, Source],
    *,
    manifest: str | None,
) -> Iterator[Issue]:
    for file, node in functions(sources):
        if manifest is None:
            yield from codec_issues(file, node)
        yield from label_issues(file, node)
