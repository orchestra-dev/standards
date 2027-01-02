from itertools import pairwise
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import RECORD_FORMAT, Issue, RuleId
from checks.base.guidance import Guided, Topic
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from checks.base.comments import Source

from standards_rust.rules.sources import named_children, node_text, rust_trees
from standards_rust.rules.use_paths import path_of, rust_imports
lazy from standards_rust.rules.clippy import ClippyBan
lazy from standards_rust.rules.sources import SyntaxNode

ASSERT_COMPARISON: Final = "assert-comparison"
ASSERTIONS: Final = FrozenOrderedSet("assert", "debug_assert")
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(ASSERT_COMPARISON): Guided(
        note=(
            "assert inequality with `assert_ne!(a, b)`, which shows both values"
            " when it fails"
        ),
        topic=Topic.TESTS,
    ),
})
LOOSER: Final = FrozenOrderedSet("&&", "||", "|", "..", "..=", "=")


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
    messages = FrozenOrderedDict.of_pairs(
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
            for line, path in FrozenOrderedSet.of(type_references(syntax))
            if (message := messages.get(path)) is not None
        )


def macro_name(node: SyntaxNode) -> str:
    *_, name = node_text(node).rpartition("::")
    return name


def condition(arguments: SyntaxNode) -> FrozenList[str]:
    tokens = FrozenList.of(node_text(child) for child in arguments.children)
    return (
        FrozenList.of(tokens[: tokens.index(",")]) if "," in tokens else tokens
    )


def in_constant(node: SyntaxNode | None) -> bool:
    if node is None:
        return False
    return node.type in {"const_block", "const_item"} or in_constant(
        node.parent
    )


def compares_unequal(arguments: SyntaxNode) -> bool:
    if in_constant(arguments):
        return False
    if any(
        comma.type == ","
        and message.type in {"string_literal", "raw_string_literal"}
        for comma, message in pairwise(arguments.children)
    ):
        return False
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
