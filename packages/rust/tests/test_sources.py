from enum import Enum
from pathlib import PurePosixPath
lazy from collections.abc import Iterator

import pytest
from checks.base.comments import Attribute, Comment
from checks.rules.repository.policy import is_source
from std.collections import FrozenList, FrozenOrderedDict
from tree_sitter import Node, Parser, Point

from standards_rust.rules import drift
from standards_rust.rules.sources import (
    RUST,
    attribute_of,
    inline_test_modules,
    is_test_only,
    named_children,
    node_text,
    parse,
    predicates,
    requires_test,
    rust_source,
    rust_trees,
)
from standards_rust.rules.use_paths import rust_imports


def found(file: str, text: str) -> FrozenList[Comment]:
    return parse(file, text=text).comments


class SourceKind(Enum):
    RUST = "rust"
    OTHER = "other"


@pytest.mark.parametrize(
    ("file", "expected"),
    FrozenList(
        (PurePosixPath("a.rs"), SourceKind.RUST),
        (PurePosixPath("a.py"), SourceKind.OTHER),
    ),
)
def test_is_source(file: PurePosixPath, *, expected: SourceKind) -> None:
    assert is_source(drift.RUST, file=file) is (expected is SourceKind.RUST)


def test_rust_strings_hold_no_comments() -> None:
    text = (
        'let s = "// not a comment"; // real\n'
        'let r = r#"/* not a comment */"#; /* block */\n'
        "let c = '/'; let b = b\"// no\";\n"
    )
    assert found("a.rs", text) == (
        Comment(
            line=1,
            kind="line",
            text="// real",
            precedes="let_declaration",
        ),
        Comment(
            line=2,
            kind="block",
            text="/* block */",
            precedes="let_declaration",
        ),
    )


def test_a_rust_comment_names_what_it_precedes() -> None:
    text = (
        "fn f() {\n"
        "    // SAFETY: one\n"
        "    // and two\n"
        "    unsafe { g() }\n"
        "    // SAFETY: three\n"
        "    let x = unsafe { g() };\n"
        "    /* SAFETY: four */\n"
        "    let y =\n"
        "        unsafe { g() };\n"
        "    // five\n"
        "    g();\n"
        "}\n"
    )
    assert FrozenList.of(
        (comment.line, comment.precedes) for comment in found("a.rs", text)
    ) == (
        (2, "unsafe_block"),
        (3, "unsafe_block"),
        (5, "unsafe_block"),
        (7, "let_declaration"),
        (10, "expression_statement"),
    )


def inline_modules(text: str) -> FrozenList[int]:
    [(_, syntax)] = rust_trees(
        FrozenOrderedDict.of({"a.rs": rust_source(text)})
    )
    return FrozenList.of(inline_test_modules(syntax))


@pytest.mark.parametrize(
    ("text", "line"),
    FrozenList(
        ("#[cfg(test)]\n// c\n#[expect(x)]\nmod t {}\n", 4),
        ('#[cfg(all(test, feature = "y"))]\nmod t {}\n', 2),
        ("#[cfg(all(unix, all(test)))]\nmod t {}\n", 2),
        ("mod t {\n    #![cfg(test)]\n}\n", 1),
        ("mod outer {\n    #[cfg(test)]\n    mod t {}\n}\n", 3),
    ),
)
def test_a_test_only_module_with_a_body_is_inline(text: str, line: int) -> None:
    assert inline_modules(text) == (line,)


@pytest.mark.parametrize(
    "text",
    FrozenList(
        "#[cfg(not(test))]\nmod t {}\n",
        "#[expect(test)]\nmod t {}\n",
        '#[cfg(any(test, feature = "y"))]\nmod t {}\n',
        '#[cfg(feature = "test")]\nmod t {}\n',
        "#[cfg(test)]\nmod t;\n",
        "#[cfg(test)]\nfn f() {}\nmod t {}\n",
        "mod t {\n    #[cfg(test)]\n    fn f() {}\n}\n",
    ),
)
def test_a_module_cfg_test_does_not_require_is_not_inline(text: str) -> None:
    assert inline_modules(text) == ()


def test_a_rust_doc_comment_is_known_by_its_marker() -> None:
    text = "/// outer\n//! inner\n/** block */\n// plain\n/* plain */\n"
    assert FrozenList.of(
        (comment.kind, comment.text) for comment in found("a.rs", text)
    ) == (
        ("doc", "/// outer"),
        ("doc", "//! inner"),
        ("doc", "/** block */"),
        ("line", "// plain"),
        ("block", "/* plain */"),
    )


def test_a_rust_comment_that_ends_its_block_precedes_nothing() -> None:
    assert found("a.rs", "fn f() {\n    g();\n    // last\n}\n") == (
        Comment(line=3, kind="line", text="// last"),
    )


def test_a_rust_attribute_keeps_its_arguments() -> None:
    text = '#[test]\n#[derive(A, B)]\n#[doc = "x"]\nfn f() {}\n'
    assert parse("a.rs", text=text).attributes == (
        Attribute(line=1, name="test", arguments=""),
        Attribute(line=2, name="derive", arguments="(A, B)"),
        Attribute(line=3, name="doc", arguments=""),
    )


def test_a_node_of_an_edited_tree_has_no_text() -> None:
    tree = Parser(RUST).parse(b"fn f() {}\n")
    tree.edit(0, 0, 1, Point(0, 0), Point(0, 0), Point(0, 1))
    assert not node_text(tree.root_node)


def attribute_items(text: str) -> Iterator[Node]:
    root = Parser(RUST).parse(text.encode()).root_node
    return (
        node for node in named_children(root) if node.type == "attribute_item"
    )


def test_an_attribute_that_is_not_cfg_test_is_not_test_only() -> None:
    items = attribute_items("#[expect(test)]\n#[cfg(test)]\n")
    assert FrozenList.of(map(is_test_only, items)) == (False, True)


def test_each_cfg_predicate_says_whether_it_requires_test() -> None:
    [item] = attribute_items("#[cfg(test, unix, all(test), all(unix))]\n")
    _, tree = attribute_of(item).named_children
    conditions = predicates(tree)
    assert FrozenList.of(map(requires_test, conditions)) == (
        True,
        False,
        True,
        False,
    )


def test_imports_name_what_each_use_binds() -> None:
    syntax = rust_source(
        """\
use a::b::*;
use a::{*};
use a::{self as e, f::g as h};
use a::b;
use ::{c, d::i};
""",
    ).syntax
    assert syntax is not None
    assert isinstance(syntax, Node)
    assert FrozenList.of(
        FrozenList.of(rust_imports(node))
        for node in named_children(syntax)
        if node.type == "use_declaration"
    ) == (
        (("*", "a::b"),),
        (("*", "a"),),
        (("e", "a"), ("h", "a::f::g")),
        (("b", "a::b"),),
        (("c", "c"), ("i", "d::i")),
    )


def test_imports_drop_the_raw_prefix_of_each_segment() -> None:
    syntax = rust_source("use ::r#a::r#b;\nuse r#c;\n").syntax
    assert syntax is not None
    assert isinstance(syntax, Node)
    assert FrozenList.of(
        FrozenList.of(rust_imports(node))
        for node in named_children(syntax)
        if node.type == "use_declaration"
    ) == ((("b", "a::b"),), (("c", "c"),))
