from itertools import chain, pairwise
from typing import Final
lazy from collections.abc import Iterator

from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from tree_sitter import Parser

from standards_rust.rules.sources import RUST, RUST_COMMENTS, named_children
lazy from standards_rust.rules.sources import SyntaxNode

RULE: Final = "fn-lines"
LIMIT: Final = 40
LAYOUT_ENDS: Final = FrozenOrderedDict.of({
    "arguments": ")",
    "array_expression": "]",
    "array_type": "]",
    "bracketed_type": ">",
    "closure_parameters": "|",
    "enum_variant_list": "}",
    "field_declaration_list": "}",
    "field_initializer_list": "}",
    "index_expression": "]",
    "ordered_field_declaration_list": ")",
    "parameters": ")",
    "parenthesized_expression": ")",
    "slice_pattern": "]",
    "struct_pattern": "}",
    "tuple_expression": ")",
    "tuple_pattern": ")",
    "tuple_struct_pattern": ")",
    "tuple_type": ")",
    "type_arguments": ">",
    "type_parameters": ">",
    "unit_expression": ")",
    "unit_type": ")",
})
MULTILINE_LITERALS: Final = FrozenOrderedSet((
    "raw_string_literal",
    "string_literal",
))


def body_tokens(body: SyntaxNode) -> Iterator[SyntaxNode]:
    if body.type in RUST_COMMENTS:
        return
    if not body.child_count or body.type in MULTILINE_LITERALS:
        yield body
        return
    for child in body.children:
        yield from body_tokens(child)


def is_layout_end(token: SyntaxNode) -> bool:
    parent = token.parent
    return (
        parent is not None
        and LAYOUT_ENDS.get(parent.type) == token.type
        and parent.child(parent.child_count - 1) == token
    )


def previous_code(token: SyntaxNode) -> SyntaxNode | None:
    sibling = token.prev_sibling
    if sibling is not None and sibling.type in RUST_COMMENTS:
        return previous_code(sibling)
    return sibling


def ends_with_layout(token: SyntaxNode, *, previous: SyntaxNode | None) -> bool:
    if token.type not in {",", ";"}:
        return is_layout_end(token)
    if previous is None or previous.end_point.row != token.start_point.row:
        return False
    sibling = previous_code(token)
    return (
        sibling is not None
        and sibling.start_byte <= previous.start_byte < sibling.end_byte
        and is_layout_end(previous)
    )


def code_rows(body: SyntaxNode) -> Iterator[int]:
    tokens = body_tokens(body)
    for previous, token in pairwise(chain((None,), tokens)):
        if token is None or ends_with_layout(token, previous=previous):
            continue
        start, end = token.start_point, token.end_point
        yield from range(start.row, end.row + (end.column > 0))


def charged_rows(body: SyntaxNode) -> int:
    rows = FrozenOrderedSet(code_rows(body))
    return len(rows)


def within_limit(text: str) -> Iterator[tuple[int, int]]:
    source = text.encode()
    syntax = Parser(RUST).parse(source).root_node
    if syntax.has_error:
        return
    for node in named_children(syntax):
        if node.type != "function_item":
            continue
        row, column = node.start_point
        body = node.child_by_field_name("body")
        if body is None or body.type != "block" or charged_rows(body) > LIMIT:
            continue
        start = node.start_byte
        prefix = source[start - column : start].decode()
        yield row + 1, len(prefix)
