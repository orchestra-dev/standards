from typing import Final
lazy from collections.abc import Iterator

from checks.base.exceptions import Issue, RuleId
from checks.base.guidance import Guided, Topic
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_rust.rules.policy import function, method
from standards_rust.rules.serde_paths import (
    DESERIALIZE,
    DESERIALIZER,
    bindings,
    bound_name,
    call_arguments,
    children,
    codec_parameters,
    codec_value_type,
)
from standards_rust.rules.sources import (
    RUST_COMMENTS,
    SiblingDirection,
    node_text,
    siblings,
)
from standards_rust.rules.use_paths import path_of
lazy from standards_rust.rules.serde_paths import CodecParameter
lazy from standards_rust.rules.sources import SyntaxNode

WIRE_ENUM: Final = "serde-wire-enum"
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(WIRE_ENUM): Guided(
        note="derive `Deserialize` on a wire enum with the accepted labels and match its named cases",
        topic=Topic.TYPES,
    ),
})
STRING_TYPES: Final = FrozenOrderedSet((
    "std::string::String",
    "alloc::string::String",
))
STRING_LITERALS: Final = FrozenOrderedSet((
    "string_literal",
    "raw_string_literal",
))


def identifier(node: SyntaxNode, *, named: str) -> bool:
    return node.type == "identifier" and node_text(node) == named


def string_input(
    node: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
    parameter: CodecParameter,
) -> bool:
    if node.type != "try_expression":
        return False
    match children(node):
        case (call,) if call.type == "call_expression":
            found = codec_value_type(call, operation="deserialize", names=names)
            return (
                found is not None
                and bound_name(found, names=names) in STRING_TYPES
                and any(
                    identifier(arg, named=parameter.name)
                    for arg in call_arguments(call)[:1]
                )
            )
        case _:
            return False


def preceding_statement(node: SyntaxNode) -> SyntaxNode | None:
    parent = node.parent
    if parent is None:
        return None
    statement = (
        parent
        if parent.type in {"let_declaration", "expression_statement"}
        else node
    )
    return next(
        (
            sibling
            for sibling in siblings(
                statement, direction=SiblingDirection.EARLIER
            )
            if sibling.type not in RUST_COMMENTS
        ),
        None,
    )


def string_origin(candidate: SyntaxNode) -> SyntaxNode | None:
    subject = candidate.child_by_field_name("value")
    if (
        subject is None
        or subject.type != "call_expression"
        or call_arguments(subject)
    ):
        return None
    match method(subject):
        case "as_str", receiver if receiver is not None:
            pass
        case _:
            return None
    if receiver.type != "identifier":
        return receiver
    previous = preceding_statement(candidate)
    if previous is None or previous.type != "let_declaration":
        return None
    pattern = previous.child_by_field_name("pattern")
    return (
        previous.child_by_field_name("value")
        if pattern is not None
        and identifier(pattern, named=node_text(receiver))
        else None
    )


def plain_label(node: SyntaxNode) -> str | None:
    if node.type not in STRING_LITERALS:
        return None
    match children(node):
        case ():
            return ""
        case (content,) if content.type == "string_content":
            return node_text(content)
        case _:
            return None


def labels_of(node: SyntaxNode) -> OrderedSequence[str | None]:
    if node.type in {"match_pattern", "or_pattern"}:
        if node.child_by_field_name("condition") is not None or any(
            child.type == "_" for child in node.children
        ):
            return FrozenList((None,))
        return FrozenList(
            label for child in children(node) for label in labels_of(child)
        )
    return FrozenList((plain_label(node),))


def error_return(node: SyntaxNode) -> SyntaxNode | None:
    if node.type in {"block", "expression_statement", "return_expression"}:
        match children(node):
            case (inner,):
                return error_return(inner)
            case _:
                return None
    called = function(node)
    if called is None or path_of(called) not in {
        "Err",
        "core::result::Result::Err",
        "std::result::Result::Err",
    }:
        return None
    match call_arguments(node):
        case (error,):
            return error
        case _:
            return None


def unknown_variant(
    arm: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
    parameter: CodecParameter,
) -> FrozenList[str | None]:
    pattern = arm.child_by_field_name("pattern")
    value = arm.child_by_field_name("value")
    if pattern is None or pattern.child_by_field_name("condition") is not None:
        return FrozenList()
    match children(pattern):
        case (binding,) if binding.type == "identifier" and value is not None:
            pass
        case _:
            return FrozenList()
    if not (error := error_return(value)) or not (called := function(error)):
        return FrozenList()
    if bound_name(called, names=names) not in {
        "serde::de::Error::unknown_variant",
        f"{parameter.type_name}::Error::unknown_variant",
    }:
        return FrozenList()
    match call_arguments(error):
        case (argument, reference) if (
            identifier(argument, named=node_text(binding))
            and reference.type == "reference_expression"
        ):
            array = reference.child_by_field_name("value")
            if array is not None and array.type == "array_expression":
                elements = children(array)
                return FrozenList(map(plain_label, elements))
        case _:
            pass
    return FrozenList()


def repeats_labels(
    node: SyntaxNode,
    *,
    names: OrderedMapping[str, str],
    parameter: CodecParameter,
) -> bool:
    match children(node.child_by_field_name("body")):
        case [first, *middle, last]:
            labels = FrozenList((first, *middle))
        case _:
            return False
    accepted = FrozenList(
        label
        for arm in labels
        if (pattern := arm.child_by_field_name("pattern")) is not None
        for label in (labels_of(pattern) or (None,))
    )
    if not accepted or None in accepted:
        return False
    repeated = unknown_variant(last, names=names, parameter=parameter)
    distinct = FrozenOrderedSet(accepted)
    return len(accepted) == len(repeated) == len(
        distinct
    ) and distinct == FrozenOrderedSet(repeated)


def top_level_match(node: SyntaxNode) -> SyntaxNode | None:
    if node.type == "let_declaration":
        value = node.child_by_field_name("value")
        return (
            value
            if value is not None and value.type == "match_expression"
            else None
        )
    if node.type == "expression_statement":
        return next(
            (
                part
                for part in children(node)
                if part.type == "match_expression"
            ),
            None,
        )
    return node if node.type == "match_expression" else None


def serde_decoder(node: SyntaxNode, *, names: OrderedMapping[str, str]) -> bool:
    parent = node.parent
    impl = parent.parent if parent is not None else None
    name = node.child_by_field_name("name")
    if (
        impl is None
        or impl.type != "impl_item"
        or name is None
        or node_text(name) != "deserialize"
    ):
        return False
    trait = impl.child_by_field_name("trait")
    return trait is not None and bound_name(trait, names=names) in DESERIALIZE


def label_matches(node: SyntaxNode) -> Iterator[SyntaxNode]:
    names = FrozenOrderedDict.of({"String": "std::string::String"}) | bindings(
        node
    )
    if not serde_decoder(node, names=names):
        return
    parameter = next(
        (
            found
            for found in codec_parameters(node)
            if found.trait in DESERIALIZER
        ),
        None,
    )
    if parameter is None:
        return
    for statement in children(node.child_by_field_name("body")):
        if not (candidate := top_level_match(statement)) or not (
            origin := string_origin(candidate)
        ):
            continue
        if string_input(
            origin, names=names, parameter=parameter
        ) and repeats_labels(candidate, names=names, parameter=parameter):
            yield candidate


def label_issues(file: str, node: SyntaxNode) -> Iterator[Issue]:
    yield from (
        Issue(
            location=f"{file}:{candidate.start_point.row + 1}",
            rule=WIRE_ENUM,
            message=(
                f"[{WIRE_ENUM}] this Serde decoder repeats its accepted labels in"
                " `unknown_variant`; derive `Deserialize` for a wire enum and"
                " match its named cases"
            ),
        )
        for candidate in label_matches(node)
    )
