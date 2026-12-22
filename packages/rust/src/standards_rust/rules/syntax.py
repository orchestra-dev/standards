from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import RECORD_FORMAT, Issue, RuleId
from checks.base.guidance import Guided, Topic
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from tree_sitter import Parser
lazy from checks.base.comments import Source

from standards_rust.rules.determinism import in_test
from standards_rust.rules.sources import (
    RUST,
    RUST_CODE,
    RUST_COMMENTS,
    is_inline_test_module,
    is_test_only,
    named_children,
    node_text,
    rust_trees,
)
from standards_rust.rules.use_paths import path_of, rust_imports
lazy from standards_rust.rules.clippy import ClippyBan
lazy from standards_rust.rules.sources import SyntaxNode

ASSERT_COMPARISON: Final = "assert-comparison"
ASSERTIONS: Final = FrozenOrderedSet(("assert", "debug_assert"))
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(ASSERT_COMPARISON): Guided(
        note=(
            "assert inequality with `assert_ne!(a, b)`, which shows both values"
            " when it fails"
        ),
        topic=Topic.TESTS,
    ),
})
LOOSER: Final = FrozenOrderedSet(("&&", "||", "|", "..", "..=", "="))


def use_references(node: SyntaxNode, *, line: int) -> Iterator[tuple[int, str]]:
    for _, imported in rust_imports(node):
        yield line, imported
        parent, _, _ = imported.rpartition("::")
        yield line, parent


def type_references(syntax: SyntaxNode) -> Iterator[tuple[int, str]]:
    for node in named_children(syntax):
        line = node.start_point.row + 1
        if node.type == "use_declaration":
            yield from use_references(node, line=line)
        elif node.type == "scoped_identifier":
            path = node.child_by_field_name("path")
            if path is not None:
                yield line, path_of(path)


def explain_ban(ban: ClippyBan) -> str:
    reason = ban.options.get("reason")
    fix = reason if isinstance(reason, str) else "fix: choose an allowed type"
    return f"uses a disallowed type `{ban.path}`; {fix}"


def type_issues(
    sources: OrderedMapping[str, Source],
    *,
    bans: Iterable[ClippyBan],
) -> Iterator[Issue]:
    messages = FrozenOrderedDict(
        (str(ban.path), explain_ban(ban))
        for ban in bans
        if str(ban.path).startswith((
            "serde_",
            "toml::",
            "ciborium::",
            "rmpv::",
        ))
    )
    for file, syntax in rust_trees(sources):
        yield from (
            Issue(
                location=f"{file}:{line}",
                message=f"[{RECORD_FORMAT}] {message}",
                rule=RECORD_FORMAT,
            )
            for line, path in FrozenOrderedSet(type_references(syntax))
            if (message := messages.get(path)) is not None
        )


def macro_name(node: SyntaxNode) -> str:
    *_, name = node_text(node).rpartition("::")
    return name


def condition(arguments: SyntaxNode) -> FrozenList[str]:
    tokens = FrozenList(node_text(child) for child in arguments.children)
    return FrozenList(tokens[: tokens.index(",")]) if "," in tokens else tokens


def compares_unequal(arguments: SyntaxNode) -> bool:
    tokens = condition(arguments)
    return tokens.count("!=") == 1 and LOOSER.isdisjoint(tokens)


def assertions(node: SyntaxNode) -> Iterator[tuple[str, SyntaxNode]]:
    for (name, bang), (_, arguments) in pairwise(pairwise(node.children)):
        macro = macro_name(name)
        if (
            macro in ASSERTIONS
            and bang.type == "!"
            and arguments.type == "token_tree"
        ):
            yield macro, arguments


def assertion_issue(file: str, *, macro: str, arguments: SyntaxNode) -> Issue:
    shown = f"use `{macro}_ne!(a, b)`, which shows both values"
    message = f"`{macro}!(a != b)` reports only that it failed; {shown}"
    return Issue(
        location=f"{file}:{arguments.start_point.row + 1}",
        message=f"[{ASSERT_COMPARISON}] {message}",
        rule=ASSERT_COMPARISON,
    )


def assertion_issues(sources: OrderedMapping[str, Source]) -> Iterator[Issue]:
    for file, syntax in rust_trees(sources):
        yield from (
            assertion_issue(file, macro=macro, arguments=arguments)
            for node in named_children(syntax)
            for macro, arguments in assertions(node)
            if compares_unequal(arguments)
        )


def test_context(node: SyntaxNode) -> bool:
    parent = node.parent
    return (
        in_test(node)
        or is_inline_test_module(node)
        or (parent is not None and test_context(parent))
    )


def first_condition(tokens: SyntaxNode) -> SyntaxNode | None:
    def expression(parent: SyntaxNode) -> SyntaxNode | None:
        match next(
            (
                child
                for child in parent.named_children
                if child.type not in RUST_COMMENTS
            ),
            None,
        ):
            case child if (
                child is not None and child.type == "parenthesized_expression"
            ):
                return expression(child)
            case child:
                return child

    text = node_text(tokens)[1:-1]
    root = (
        Parser(RUST).parse(f"fn test() {{ check({text}); }}".encode()).root_node
    )
    if root.has_error:
        return None
    arguments = next(
        (node for node in named_children(root) if node.type == "arguments"),
        None,
    )
    return expression(arguments) if arguments is not None else None


def predicate(node: SyntaxNode) -> bool:
    tokens = next(
        (child for child in node.named_children if child.type == "token_tree"),
        None,
    )
    if tokens is None or (condition_node := first_condition(tokens)) is None:
        return False
    operator = condition_node.child_by_field_name("operator")
    return operator is None or node_text(operator) not in {"==", "!="}


type SourcePoint = tuple[PurePosixPath, tuple[int, int]]


def test_sites(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    candidates: OrderedSet[SourcePoint],
    kind: str,
) -> Iterator[SourcePoint]:
    parser = Parser(RUST)
    for path in FrozenOrderedSet(path for path, _ in candidates):
        match texts.get(path):
            case None:
                continue
            case source:
                root = parser.parse(source.encode()).root_node
        yield from context_sites(
            root,
            path=path,
            kind=kind,
            candidates=candidates,
        )


def test_source(root: SyntaxNode, *, path: PurePosixPath) -> bool:
    return RUST_CODE.side(path) == "tests" or any(
        child.type == "inner_attribute_item" and is_test_only(child)
        for child in root.named_children
    )


def matching_nodes(root: SyntaxNode, *, kind: str) -> Iterator[SyntaxNode]:
    for node in named_children(root):
        if node.type == kind and (
            kind != "macro_invocation" or predicate(node)
        ):
            yield node


def context_sites(
    root: SyntaxNode,
    *,
    path: PurePosixPath,
    kind: str,
    candidates: OrderedSet[SourcePoint],
) -> Iterator[SourcePoint]:
    tests = test_source(root, path=path)
    for node in matching_nodes(root, kind=kind):
        point = path, (node.start_point.row + 1, node.start_point.column)
        if point in candidates and (tests or test_context(node)):
            yield point
