import re
from typing import Final
lazy from collections.abc import Iterator

import tree_sitter_typescript
from checks.base.comments import Comment, ParseStatus, Source
from checks.base.exceptions import Issue
from checks.rules.repository.comment_rule import file_issues, reshaped
from checks.rules.repository.record_formats import (
    DELIMITERS,
    JOINS,
    SPLITS,
    TRIMS,
    record_format_issues,
)
from checks.rules.repository.suppressions import marker_issues
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from tree_sitter import Language, Node, Parser
lazy from checks.base.comments import Kind
lazy from checks.base.exceptions import ExceptedSources
lazy from checks.rules.repository.drift import Snapshot

type SyntaxNode = Node

TYPESCRIPT: Final = Language(tree_sitter_typescript.language_typescript())
TSX: Final = Language(tree_sitter_typescript.language_tsx())
WITHOUT_JSX: Final = FrozenList(".ts", ".mts", ".cts")

MARKERS: Final = FrozenOrderedDict.of({
    r"@ts-(?:ignore|expect-error|nocheck)": "tsc",
    r"Stryker\s+(?:disable|restore)": "Stryker",
    r"(?:c8|istanbul|node:coverage)\s+ignore": "coverage",
    r"(?:es|ox)lint-(?:disable|enable)": "oxlint",
    r"prettier-ignore": "oxfmt",
})
OPENING: Final = r"(?://|/\*)\s*"
MARKER: Final = re.compile(rf"{OPENING}(?:{'|'.join(MARKERS)})")
TOOLS: Final = FrozenOrderedDict.of({
    re.compile(rf"{OPENING}(?:{pattern})"): tool
    for pattern, tool in MARKERS.items()
})
DIRECTIVE: Final = re.compile(r"///\s*<reference\b")
KNIP_TAG: Final = re.compile(r"@(?:public|beta|alias|internal)(?![A-Za-z0-9_])")
WRITES: Final = FrozenOrderedSet(
    "fs.writeFile", "fs.writeFileSync", "fs.promises.writeFile"
)
READS: Final = FrozenOrderedSet(
    "fs.readFile", "fs.readFileSync", "fs.promises.readFile"
)
WRAPPERS: Final = FrozenOrderedSet(
    "await_expression", "non_null_expression", "parenthesized_expression"
)
NODE_MODULES: Final = FrozenOrderedDict.of({
    "fs": "fs",
    "fs/promises": "fs.promises",
})


def node_text(node: Node) -> str:
    return (node.text or b"").decode()


def named_children(node: Node) -> Iterator[Node]:
    yield node
    for child in node.named_children:
        yield from named_children(child)


def typescript_kind(text: str) -> Kind:
    if text.startswith("//"):
        return "line"
    return "doc" if text.startswith("/**") and text != "/**/" else "block"


def typescript_comments(root: Node) -> Iterator[Comment]:
    for node in named_children(root):
        if node.type != "comment":
            continue
        body = node_text(node).strip()
        yield Comment(
            line=node.start_point.row + 1,
            kind=typescript_kind(body),
            text=body,
        )


def typescript_syntax(file: str, *, text: str) -> SyntaxNode:
    grammar = TYPESCRIPT if file.endswith(FrozenList.of(WITHOUT_JSX)) else TSX
    return Parser(grammar).parse(text.encode()).root_node


def parse(file: str, *, text: str) -> Source:
    root = typescript_syntax(file, text=text)
    return Source(
        text=text,
        comments=FrozenList.of(typescript_comments(root)),
        parse_status=(
            ParseStatus.PARTIAL if root.has_error else ParseStatus.COMPLETE
        ),
        syntax=root,
    )


def unwrapped(node: SyntaxNode) -> SyntaxNode:
    if node.type not in WRAPPERS:
        return node
    child = next(reversed(node.named_children))
    return unwrapped(child)


def method(node: SyntaxNode) -> tuple[str | None, SyntaxNode | None]:
    callee = node.child_by_field_name("function")
    if callee is not None:
        member = callee.child_by_field_name("property")
        if member is not None:
            return node_text(member), callee.child_by_field_name("object")
    return None, None


def arguments(node: SyntaxNode) -> OrderedSequence[SyntaxNode]:
    return FrozenList.of(
        argument
        for found in node.children_by_field_name("arguments")
        for argument in found.named_children
    )


def delimiter(node: SyntaxNode) -> bool:
    return node.type == "string" and node_text(node)[1:-1] in DELIMITERS


def separated(node: SyntaxNode, *, names: OrderedSet[str]) -> bool:
    name, _ = method(node)
    position = int(name == "splitn")
    return name in names and any(
        delimiter(arg) for arg in arguments(node)[position : position + 1]
    )


def untrimmed(node: SyntaxNode) -> SyntaxNode:
    bare = unwrapped(node)
    name, receiver = method(bare)
    return (
        untrimmed(receiver) if name in TRIMS and receiver is not None else bare
    )


def reads_file(node: SyntaxNode, *, bindings: OrderedMapping[str, str]) -> bool:
    callee = untrimmed(node).child_by_field_name("function")
    return callee is not None and bound_path(callee, bindings=bindings) in READS


def matches_tree(
    node: SyntaxNode,
    *,
    bindings: OrderedMapping[str, str],
) -> bool:
    callee = node.child_by_field_name("function")
    if callee is None:
        return False
    if bound_path(callee, bindings=bindings) in WRITES:
        return any(
            separated(unwrapped(arg), names=JOINS)
            for arg in arguments(node)[1:2]
        )
    _, receiver = method(node)
    return (
        receiver is not None
        and separated(node, names=SPLITS)
        and reads_file(receiver, bindings=bindings)
    )


def bound_path(
    callee: SyntaxNode,
    *,
    bindings: OrderedMapping[str, str],
) -> str | None:
    base, between, suffix = node_text(callee).partition(".")
    match bindings.get(base):
        case None:
            return None
        case bound:
            return f"{bound}{between}{suffix}"


def specifier_binding(
    child: SyntaxNode,
    *,
    module: str,
) -> Iterator[tuple[str, str]]:
    name = child.child_by_field_name("name")
    alias = child.child_by_field_name("alias")
    if name is not None and not any(
        token.type == "type" for token in child.children
    ):
        yield (
            node_text(alias if alias is not None else name),
            f"{module}.{node_text(name)}",
        )


def import_bindings(node: SyntaxNode) -> Iterator[tuple[str, str]]:
    source = node.child_by_field_name("source")
    if (
        node.type != "import_statement"
        or source is None
        or any(child.type == "type" for child in node.children)
    ):
        return
    match NODE_MODULES.get(node_text(source)[1:-1].removeprefix("node:")):
        case None:
            return
        case module:
            yield from module_bindings(node, module=module)


def module_bindings(
    node: SyntaxNode,
    *,
    module: str,
) -> Iterator[tuple[str, str]]:
    for child in named_children(node):
        if child.type in {"import_clause", "namespace_import"}:
            yield from (
                (node_text(name), module)
                for name in child.named_children
                if name.type == "identifier"
            )
        elif child.type == "import_specifier":
            yield from specifier_binding(child, module=module)


def record_lines(source: Source) -> Iterator[int]:
    match source.syntax:
        case Node() as syntax:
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
        case _:
            return


def is_suppression(comment: Comment) -> bool:
    return bool(MARKER.search(comment.text))


def failure(comment: Comment) -> str:
    if DIRECTIVE.match(comment.text):
        return (
            "triple-slash directive; fix: name it in"
            " `compilerOptions.types` in tsconfig.json"
        )
    return reshaped(comment, documentation="JSDoc comment")


def tag_issues(file: str, *, source: Source) -> Iterator[Issue]:
    yield from (
        Issue(
            location=f"{file}:{comment.line}",
            message=(
                f"knip tag `{tag}` takes the code after it out of the"
                " dead-code checks; fix: remove it"
            ),
        )
        for comment in source.comments
        for tag in FrozenOrderedSet.of(
            found.group() for found in KNIP_TAG.finditer(comment.text)
        )
    )


def suppression_comments(source: Source) -> FrozenList[Comment]:
    return FrozenList.of(filter(is_suppression, source.comments))


def suppressed(
    parsed: OrderedMapping[str, Source],
) -> OrderedMapping[str, FrozenList[Comment]]:
    return FrozenOrderedDict.of_pairs(
        (file, suppression_comments(source)) for file, source in parsed.items()
    )


def findings(
    _snapshot: Snapshot,
    *,
    parsed: OrderedMapping[str, Source],
) -> Iterator[Issue]:
    for file, source in parsed.items():
        yield from tag_issues(file, source=source)
        yield from file_issues(
            file,
            source=source,
            kept=suppression_comments(source),
            failures=FrozenOrderedDict.of_pairs(
                (comment, failure(comment)) for comment in source.comments
            ),
        )
    yield from record_format_issues(
        FrozenOrderedDict.of_pairs(
            (file, FrozenList.of(record_lines(source)))
            for file, source in parsed.items()
        ),
    )


def suppressions(excepted: ExceptedSources) -> Iterator[Issue]:
    yield from marker_issues(TOOLS, markers=suppressed(excepted.parsed))
