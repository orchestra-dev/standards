from enum import Enum
from itertools import dropwhile, groupby, islice, takewhile
from typing import Final
lazy from collections.abc import Iterator

import tree_sitter_rust
from checks.base.comments import Attribute, Comment, ParseStatus, Source
from checks.base.globs import declared_globs
from checks.base.sides import Files
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from tree_sitter import Language, Node, Parser

type SyntaxNode = Node

RUST_CODE: Final = Files(
    files=declared_globs(("**/*.rs",)),
    tests=declared_globs(("**/tests.rs", "**/*_tests.rs")),
)

RUST: Final = Language(tree_sitter_rust.language())
RUST_COMMENTS: Final = FrozenOrderedSet(("line_comment", "block_comment"))
ATTRIBUTES: Final = FrozenOrderedSet(("attribute_item", "inner_attribute_item"))
BEFORE_ITEM: Final = FrozenOrderedSet(("attribute_item", *RUST_COMMENTS))
STATEMENTS: Final = FrozenOrderedSet((
    "expression_statement",
    "let_declaration",
))
UNSAFE: Final = "unsafe_block"


def node_text(node: Node) -> str:
    return (node.text or b"").decode()


def named_children(node: Node) -> Iterator[Node]:
    yield node
    for child in node.named_children:
        yield from named_children(child)


def has_doc_marker(node: Node) -> bool:
    return node.child_by_field_name("doc") is not None


def opens_unsafe(statement: Node) -> bool:
    return any(
        node.type == UNSAFE
        and node.start_point.row == statement.start_point.row
        for node in named_children(statement)
    )


class SiblingDirection(Enum):
    EARLIER = "earlier"
    LATER = "later"


def siblings(node: Node, *, direction: SiblingDirection) -> Iterator[Node]:
    def before_node(child: Node) -> bool:
        return child != node

    match node.parent:
        case Node(named_children=children):
            ordered = (
                reversed(children)
                if direction is SiblingDirection.EARLIER
                else iter(children)
            )
            beyond = dropwhile(before_node, ordered)
            return islice(beyond, 1, None)
        case _:
            return iter(())


def preceded(comment: Node) -> str:
    def is_comment(node: Node) -> bool:
        return node.type in RUST_COMMENTS

    later = siblings(comment, direction=SiblingDirection.LATER)
    sibling = next(dropwhile(is_comment, later), None)
    if sibling is None:
        return ""
    if sibling.type in STATEMENTS and opens_unsafe(sibling):
        return UNSAFE
    return sibling.type


def rust_comment(node: Node) -> Comment:
    line, text = node.start_point.row + 1, node_text(node).strip()
    if has_doc_marker(node):
        return Comment(line=line, kind="doc", text=text)
    kind = "line" if node.type == "line_comment" else "block"
    return Comment(line=line, kind=kind, text=text, precedes=preceded(node))


def attribute_of(node: Node) -> Node:
    return next(
        child for child in node.named_children if child.type == "attribute"
    )


def rust_attribute(node: Node) -> Attribute:
    path, *rest = attribute_of(node).named_children
    arguments = next(
        (node_text(child) for child in rest if child.type == "token_tree"),
        "",
    )
    return Attribute(
        line=node.start_point.row + 1,
        name=node_text(path),
        arguments=arguments,
    )


def predicates(tree: Node) -> Iterator[FrozenList[Node]]:
    for comma, tokens in groupby(tree.children[1:-1], key=is_comma):
        if not comma:
            yield FrozenList(tokens)


def is_comma(node: Node) -> bool:
    return node.type == ","


def requires_test(predicate: OrderedSequence[Node]) -> bool:
    match predicate:
        case (token,) if node_text(token) == "test":
            return True
        case (identifier, tree) if (
            identifier.type == "identifier"
            and node_text(identifier) == "all"
            and tree.type == "token_tree"
        ):
            terms = predicates(tree)
            return any(map(requires_test, terms))
        case _:
            return False


def is_test_only(node: Node) -> bool:
    match attribute_of(node).named_children:
        case [path, tree] if node_text(path) == "cfg":
            terms = predicates(tree)
            return any(map(requires_test, terms))
        case _:
            return False


def outer_attributes(item: Node) -> Iterator[Node]:
    def before_item(sibling: Node) -> bool:
        return sibling.type in BEFORE_ITEM

    earlier = siblings(item, direction=SiblingDirection.EARLIER)
    return takewhile(before_item, earlier)


def is_inline_test_module(node: Node) -> bool:
    body = node.child_by_field_name("body")
    if node.type != "mod_item" or body is None:
        return False
    outer = (
        sibling
        for sibling in outer_attributes(node)
        if sibling.type == "attribute_item"
    )
    inner = (
        child
        for child in body.named_children
        if child.type == "inner_attribute_item"
    )
    return any(map(is_test_only, (*outer, *inner)))


def rust_source(text: str) -> Source:
    tree = Parser(RUST).parse(text.encode())
    nodes = FrozenList(named_children(tree.root_node))
    return Source(
        text=text,
        comments=FrozenList(
            rust_comment(node) for node in nodes if node.type in RUST_COMMENTS
        ),
        attributes=FrozenList(
            rust_attribute(node) for node in nodes if node.type in ATTRIBUTES
        ),
        parse_status=ParseStatus.PARTIAL
        if tree.root_node.has_error
        else ParseStatus.COMPLETE,
        syntax=tree.root_node,
    )


def parse(_file: str, *, text: str) -> Source:
    return rust_source(text)


def rust_trees(
    sources: OrderedMapping[str, Source],
) -> Iterator[tuple[str, SyntaxNode]]:
    for file, source in sources.items():
        if file.endswith(".rs"):
            match source.syntax:
                case Node() as syntax:
                    yield file, syntax
                case _:
                    pass


def inline_test_modules(syntax: SyntaxNode) -> Iterator[int]:
    yield from (
        node.start_point.row + 1
        for node in named_children(syntax)
        if is_inline_test_module(node)
    )
