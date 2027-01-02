import re
from ast import (
    AsyncFunctionDef,
    Attribute,
    Call,
    ClassDef,
    Constant,
    Expr,
    FunctionDef,
    Module,
    expr,
    walk,
)
from io import StringIO
from re import IGNORECASE
from tokenize import COMMENT, TokenError, generate_tokens
from typing import Final
lazy from collections.abc import Iterator

from checks.base.comments import Comment, ParseStatus, Source
from checks.base.imports import parsed_module
from checks.rules.repository.comment_rule import file_issues, reshaped
from checks.rules.repository.record_formats import (
    DELIMITERS,
    SPLITS,
    TRIMS,
    record_format_issues,
)
from checks.rules.repository.suppressions import marker_issues
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok, catching
lazy from checks.base.exceptions import ExceptedSources, Issue
lazy from checks.rules.repository.drift import Snapshot
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_python.rules import untyped_adapters

MARKERS: Final = FrozenOrderedDict.of({
    r"noqa\b": "ruff",
    r"ruff\s*:": "ruff",
    r"type\s*:\s*ignore": "basedpyright",
    r"(?:based)?pyright\s*:": "basedpyright",
    r"pragma\s*:\s*no\s+mutate": "mutmut",
    r"pragma\s*:\s*no\s+cover": "coverage",
    r"fmt\s*:\s*(?:off|skip)": "ruff format",
    r"isort\s*:\s*skip": "ruff",
    r"scbc\s+(?:ignore|boundary)\b": "scb-check",
})
OPENING: Final = r"#\s*"
MARKER: Final = re.compile(rf"{OPENING}(?:{'|'.join(MARKERS)})", IGNORECASE)
TOOLS: Final = FrozenOrderedDict.of({
    re.compile(rf"{OPENING}(?:{pattern})", IGNORECASE): tool
    for pattern, tool in MARKERS.items()
})
TYPE_COMMENT: Final = re.compile(r"#\s*type\s*:")


def python_syntax(text: str) -> Module | None:
    match parsed_module(text):
        case Ok(tree):
            return tree
        case _:
            return None


def python_docstrings(text: str, *, tree: Module) -> Iterator[Comment]:
    lines = text.splitlines()
    for node in walk(tree):
        match node:
            case Module() | ClassDef() | FunctionDef() | AsyncFunctionDef() if (
                node.body
            ):
                pass
            case _:
                continue
        match next(iter(node.body)):
            case Expr(value=Constant(value=str())) as first:
                start, end = (
                    first.lineno - 1,
                    (first.end_lineno or first.lineno),
                )
                source = "\n".join(lines[start:end])
                yield Comment(
                    line=first.lineno,
                    kind="docstring",
                    text=source.strip(),
                )
            case _:
                pass


@catching(SyntaxError, TokenError)
def comment_tokens(text: str) -> OrderedSequence[Comment]:
    return FrozenList.of(
        Comment(line=line, kind="line", text=token.string.strip())
        for token in generate_tokens(StringIO(text).readline)
        if token.type == COMMENT
        and not (token.start == (1, 0) and token.string.startswith("#!"))
        for line, _ in (token.start,)
    )


def python_comments(text: str) -> Iterator[Comment]:
    match comment_tokens(text):
        case Ok(comments):
            yield from comments
        case _:
            return


def parse(_file: str, *, text: str) -> Source:
    def line_of(comment: Comment) -> int:
        return comment.line

    tree = python_syntax(text)
    docstrings = python_docstrings(text, tree=tree) if tree is not None else ()
    found = FrozenList.of(
        sorted(
            (*python_comments(text), *docstrings),
            key=line_of,
        ),
    )
    return Source(
        text=text,
        comments=found,
        parse_status=ParseStatus.COMPLETE
        if tree is not None
        else ParseStatus.PARTIAL,
        syntax=tree,
    )


def python_delimiter(node: expr) -> bool:
    return (
        isinstance(node, Constant)
        and isinstance(node.value, str)
        and node.value in DELIMITERS
    )


def python_join(node: expr) -> bool:
    return (
        isinstance(node, Call)
        and isinstance(node.func, Attribute)
        and node.func.attr == "join"
        and python_delimiter(node.func.value)
    )


def untrimmed(node: expr) -> expr:
    match node:
        case Call(func=Attribute(attr=attribute, value=value)) if (
            attribute in TRIMS
        ):
            return untrimmed(value)
        case _:
            return node


def python_read(node: expr) -> bool:
    match untrimmed(node):
        case Call(func=Attribute(attr="read_text")):
            return True
        case _:
            return False


def python_written(call: Call) -> bool:
    return any(python_join(arg) for arg in call.args[:1]) or any(
        item.arg == "data" and python_join(item.value) for item in call.keywords
    )


def python_split(call: Call) -> bool:
    return any(python_delimiter(arg) for arg in call.args[:1]) or any(
        item.arg == "sep" and python_delimiter(item.value)
        for item in call.keywords
    )


def python_match(call: Call) -> bool:
    callee = call.func
    return isinstance(callee, Attribute) and (
        (callee.attr == "write_text" and python_written(call))
        or (
            callee.attr in SPLITS
            and python_split(call)
            and python_read(callee.value)
        )
    )


def record_lines(source: Source) -> Iterator[int]:
    match source.syntax:
        case Module() as tree:
            for node in walk(tree):
                match node:
                    case Call() if python_match(node):
                        yield node.lineno
                    case _:
                        pass
        case _:
            pass


def is_suppression(comment: Comment) -> bool:
    return comment.kind == "line" and bool(MARKER.search(comment.text))


def failure(comment: Comment) -> str:
    if TYPE_COMMENT.match(comment.text):
        return "type comment; fix: use an annotation"
    return reshaped(comment, documentation="docstring")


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
    yield from untyped_adapters.issues(parsed)


def suppressions(excepted: ExceptedSources) -> Iterator[Issue]:
    yield from marker_issues(TOOLS, markers=suppressed(excepted.parsed))
