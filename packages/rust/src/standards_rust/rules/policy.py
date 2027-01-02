import re
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from checks.base.exceptions import ExceptedSources, Exceptions, Issue
from checks.base.items import UNNAMED
from checks.base.values import matches
from checks.rules.repository.comment_rule import blocks, file_issues, reshaped
from checks.rules.repository.record_formats import (
    DELIMITERS,
    JOINS,
    SPLITS,
    TRIMS,
    record_format_issues,
)
from checks.rules.repository.suppressions import attribute_lints
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from tree_sitter import Node
lazy from checks.base.comments import Attribute, Comment, Source
lazy from std.collections import OrderedSequence

from standards_rust.rules.sources import (
    UNSAFE,
    inline_test_modules,
    named_children,
    node_text,
    rust_trees,
)
from standards_rust.rules.use_paths import rust_imports
lazy from standards_rust.rules.sources import SyntaxNode

SAFETY: Final = re.compile(r"(?://|/\*)\s*SAFETY:")
SUPPRESSING: Final = re.compile(r"\b(allow|expect|skip)\b")
FORBIDDEN_ATTRIBUTES: Final = FrozenOrderedSet(
    "allow", "mutants::skip", "rustfmt::skip"
)
LINT_FIX: Final = (
    "silences a lint; fix: change the code so the lint passes, or, if it"
    " can't apply, `#[expect]` it with an exception for the lint and its"
    " reason"
)
ATTRIBUTE_FIXES: Final = FrozenOrderedDict.of({
    "mutants::skip": (
        "hides code from cargo-mutants; fix: drop it so cargo-mutants"
        " counts the code's mutants"
    ),
    "rustfmt::skip": (
        "hides code from rustfmt; fix: drop it and let rustfmt format the code"
    ),
})
INLINE_TESTS: Final = (
    "inline test module; fix: move its tests to `tests/` to test the public"
    " API, or to a file of their own, such as `tests.rs`, declared with"
    " `#[cfg(test)] mod tests;`"
)
INTEGRATION_TESTS: Final = "**/tests/**"
WRAPPED_TESTS: Final = (
    "test-only module in a file under `tests/`, which cargo builds only for"
    " tests; fix: replace the wrapper with `#![cfg(test)]` at the top of the"
    " file when its helpers need clippy's test allowances, or drop it and"
    " keep the tests"
)
WRITES: Final = FrozenOrderedSet("std::fs::write")
READS: Final = FrozenOrderedSet("std::fs::read_to_string")
WRAPPERS: Final = FrozenOrderedSet(
    "await_expression",
    "parenthesized_expression",
    "reference_expression",
    "try_expression",
)


def unwrapped(node: SyntaxNode) -> SyntaxNode:
    if node.type in WRAPPERS:
        inner = next(reversed(node.named_children))
        return unwrapped(inner)
    return node


def function(node: SyntaxNode) -> SyntaxNode | None:
    callee = node.child_by_field_name("function")
    if callee is not None and callee.type == "generic_function":
        return callee.child_by_field_name("function")
    return callee


def method(node: SyntaxNode) -> tuple[str, SyntaxNode | None] | None:
    callee = function(node)
    if callee is not None:
        member = callee.child_by_field_name("field")
        if member is not None:
            return node_text(member), callee.child_by_field_name("value")
    return None


def arguments(node: SyntaxNode) -> OrderedSequence[SyntaxNode]:
    return FrozenList.of(
        argument
        for found in node.children_by_field_name("arguments")
        for argument in found.named_children
    )


def delimiter(node: SyntaxNode) -> bool:
    return (
        node.type in {"string_literal", "char_literal"}
        and node_text(node)[1:-1] in DELIMITERS
    )


def separated(node: SyntaxNode, *, names: OrderedSet[str]) -> bool:
    called = method(node)
    if called is None:
        return False
    name, _ = called
    position = int(name == "splitn")
    return name in names and any(
        delimiter(arg) for arg in arguments(node)[position : position + 1]
    )


def untrimmed(node: SyntaxNode) -> SyntaxNode:
    found = unwrapped(node)
    match method(found):
        case name, receiver if name in TRIMS and receiver is not None:
            return untrimmed(receiver)
        case _:
            return found


def reads_file(node: SyntaxNode, *, bindings: OrderedMapping[str, str]) -> bool:
    callee = function(untrimmed(node))
    return callee is not None and bound_path(callee, bindings=bindings) in READS


def matches_tree(
    node: SyntaxNode,
    *,
    bindings: OrderedMapping[str, str],
) -> bool:
    callee = function(node)
    if callee is None:
        return False
    if bound_path(callee, bindings=bindings) in WRITES:
        return any(
            separated(unwrapped(arg), names=JOINS)
            for arg in arguments(node)[1:2]
        )
    match method(node):
        case _, receiver if receiver is not None:
            return separated(node, names=SPLITS) and reads_file(
                receiver, bindings=bindings
            )
        case _:
            return False


def bound_path(
    callee: SyntaxNode,
    *,
    bindings: OrderedMapping[str, str],
) -> str | None:
    text = node_text(callee)
    if text.startswith("std::fs::"):
        return text
    separator = "::" if callee.type == "scoped_identifier" else "."
    base, between, suffix = text.partition(separator)
    match bindings.get(base):
        case None:
            return None
        case bound:
            return f"{bound}{between}{suffix}"


def import_bindings(node: SyntaxNode) -> Iterator[tuple[str, str]]:
    if node.type == "use_declaration":
        yield from (
            (name, path)
            for name, path in rust_imports(node)
            if path in {"std::fs", *READS, *WRITES}
        )


def record_lines(source: Source) -> Iterator[int]:
    syntax = source.syntax
    match syntax:
        case Node():
            pass
        case _:
            return
    bindings = FrozenOrderedDict.of_pairs(
        binding
        for child in syntax.named_children
        for binding in import_bindings(child)
    )
    yield from (
        node.start_point.row + 1
        for node in named_children(syntax)
        if matches_tree(node, bindings=bindings)
    )


def is_safety(block: OrderedSequence[Comment]) -> bool:
    first = next(iter(block))
    last = next(reversed(block))
    return bool(SAFETY.match(first.text)) and last.precedes == UNSAFE


def kept(source: Source) -> Iterator[Comment]:
    for block in blocks(source.comments):
        if is_safety(block):
            yield from block


def failure(comment: Comment) -> str:
    return reshaped(comment, documentation="doc comment")


def attribute_issue(
    file: PurePosixPath,
    *,
    attribute: Attribute,
    exceptions: Exceptions,
) -> Iterator[Issue]:
    where, name = f"{file}:{attribute.line}", attribute.name
    arguments = attribute.arguments
    if name == "expect":
        yield from (
            Issue(
                location=where,
                message=(
                    f"`#[expect({lint})]` silences `{lint}`; fix: change the code"
                    f" so `{lint}` passes and drop it, or, if the lint can't"
                    f" apply, a `{lint}` exception with its reason"
                ),
            )
            for lint in attribute_lints(arguments)
            if not exceptions.covers(lint, path=file, item=UNNAMED)
        )
    elif name in FORBIDDEN_ATTRIBUTES or (
        name == "cfg_attr" and SUPPRESSING.search(arguments)
    ):
        fix = ATTRIBUTE_FIXES.get(name, LINT_FIX)
        yield Issue(location=where, message=f"`#[{name}{arguments}]` {fix}")


def suppressions(excepted: ExceptedSources) -> Iterator[Issue]:
    attributes = (
        (PurePosixPath(file), attribute)
        for file, source in excepted.parsed.items()
        for attribute in source.attributes
    )
    yield from (
        issue
        for file, attribute in attributes
        for issue in attribute_issue(
            file,
            attribute=attribute,
            exceptions=excepted.exceptions,
        )
    )


def test_module_issues(
    sources: OrderedMapping[str, Source],
) -> Iterator[Issue]:
    yield from (
        Issue(
            location=f"{file}:{line}",
            message=WRAPPED_TESTS
            if matches(PurePosixPath(file), glob=INTEGRATION_TESTS)
            else INLINE_TESTS,
        )
        for file, syntax in rust_trees(sources)
        for line in inline_test_modules(syntax)
    )


def source_issues(sources: OrderedMapping[str, Source]) -> Iterator[Issue]:
    for file, source in sources.items():
        preserved = FrozenList.of(kept(source))
        yield from file_issues(
            file,
            source=source,
            kept=preserved,
            failures=FrozenOrderedDict.of_pairs(
                (comment, failure(comment)) for comment in source.comments
            ),
        )
    yield from record_format_issues(
        FrozenOrderedDict.of_pairs(
            (file, FrozenList.of(record_lines(source)))
            for file, source in sources.items()
        ),
    )
