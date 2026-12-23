from typing import Final, final
lazy from collections.abc import Iterator

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Err, catching
from tree_sitter import Node, Parser

from standards_rust.rules.sources import (
    ATTRIBUTES,
    BEFORE_ITEM,
    RUST,
    RUST_COMMENTS,
    UNSAFE,
    named_children,
)

EXCLUDED: Final = FrozenOrderedSet((
    *ATTRIBUTES,
    *RUST_COMMENTS,
    UNSAFE,
    "async_block",
    "await_expression",
    "break_expression",
    "const_block",
    "continue_expression",
    "empty_statement",
    "expression_statement",
    "for_expression",
    "gen_block",
    "if_expression",
    "label",
    "let_declaration",
    "loop_expression",
    "macro_definition",
    "macro_invocation",
    "match_expression",
    "parameter",
    "return_expression",
    "try_block",
    "try_expression",
    "while_expression",
    "yield_expression",
))


@final
@record
class Candidate:
    line: int
    column: int
    bare: bytes


def annotated_argument(closure: Node) -> bool:
    before, after = closure.prev_sibling, closure.next_sibling
    return (before is not None and before.type in BEFORE_ITEM) or (
        after is not None and after.type in RUST_COMMENTS
    )


def method_argument(closure: Node) -> bool:
    arguments = closure.parent
    if arguments is None or arguments.type != "arguments":
        return False
    call = arguments.parent
    if call is None or call.type != "call_expression":
        return False
    callee = call.child_by_field_name("function")
    function = (
        callee.child_by_field_name("function")
        if callee is not None and callee.type == "generic_function"
        else callee
    )
    return function is not None and function.type == "field_expression"


def expression_body(closure: Node) -> tuple[Node, Node] | None:
    body = closure.child_by_field_name("body")
    if body is None or body.type != "block":
        return None
    if closure.child_by_field_name("return_type") is not None:
        return None
    match body.children:
        case [left, expression, right] if (
            left.type == "{"
            and right.type == "}"
            and expression.is_named
            and expression.type != "block"
            and all(
                node.type not in EXCLUDED for node in named_children(closure)
            )
        ):
            return body, expression
        case _:
            return None


def same_syntax(
    original: Node,
    revised: Node,
    *,
    block: Node,
    expression: Node,
) -> bool:
    before = expression if original == block else original
    if before.kind_id != revised.kind_id:
        return False
    if before.child_count != revised.child_count:
        return False
    if not revised.child_count:
        return before.text == revised.text
    return all(
        before.field_name_for_child(index)
        == revised.field_name_for_child(index)
        and same_syntax(
            child, revised.child(index), block=block, expression=expression
        )
        for index, child in enumerate(before.children)
    )


def formatter_skip(attribute: Node) -> bool:
    return any(
        node.type == "identifier"
        and (node.text or b"").removeprefix(b"r#")
        in {b"rustfmt", b"rustfmt_skip"}
        for node in named_children(attribute)
    )


def method_closures(root: Node) -> Iterator[Node]:
    nodes = FrozenList(named_children(root))
    if any(node.type in ATTRIBUTES and formatter_skip(node) for node in nodes):
        return
    yield from (
        node
        for node in nodes
        if node.type == "closure_expression" and method_argument(node)
    )


def elisions(
    parser: Parser,
    root: Node,
    *,
    source: bytes,
) -> Iterator[Candidate]:
    for closure in method_closures(root):
        body = expression_body(closure)
        if body is None or annotated_argument(closure):
            continue
        block, expression = body
        bare = (
            source[: block.start_byte]
            + b" "
            + source[expression.start_byte : expression.end_byte]
            + source[block.end_byte :]
        )
        revised = parser.parse(bare).root_node
        if revised.has_error or not same_syntax(
            root, revised, block=block, expression=expression
        ):
            continue
        row, byte_column = closure.start_point
        line_start = closure.start_byte - byte_column
        prefix = source[line_start : closure.start_byte]
        yield Candidate(line=row + 1, column=len(prefix.decode()), bare=bare)


@catching(UnicodeDecodeError)
def decoded(source: bytes) -> str:
    return source.decode()


def candidates(source: bytes) -> FrozenList[Candidate]:
    match decoded(source):
        case Err():
            return FrozenList()
        case _:
            pass
    parser = Parser(RUST)
    root = parser.parse(source).root_node
    if root.has_error:
        return FrozenList()
    return FrozenList(elisions(parser, root, source=source))
