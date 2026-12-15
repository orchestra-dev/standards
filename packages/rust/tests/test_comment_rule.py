from typing import Final

import pytest
from checks.rules.repository.policy import Policy
from standards_rust.rules.drift import RUST
from standards_testkit.helpers import entry, lines, posix_paths
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.collections import ReadableMapping

from tests.texts import policy_run

STD: Final = "C:/standards"
RESHAPE: Final = (
    "fix: name, type or restructure the code so it needs none,"
    " or, if it explains what we can't reshape, a `comment` exception with"
    " its reason"
)


def checked(texts: ReadableMapping[str, str]) -> FrozenList[str]:
    files = FrozenList(path for path in texts if path != "exceptions.toml")
    return lines(
        policy_run(
            Policy(configuration=RUST, standards=STD, files=posix_paths(files)),
            texts,
        ),
    )


def failed(*places: str, why: str = "comment") -> FrozenList[str]:
    return FrozenList((
        *(f"{place}: {why}; {RESHAPE}" for place in places),
        f"Found {len(places)} issues",
    ))


def test_a_rust_doc_comment_fails() -> None:
    text = "/// Public.\npub fn a() {}\n"
    assert checked(FrozenOrderedDict.of({"src/lib.rs": text})) == failed(
        "src/lib.rs:1",
        why="doc comment",
    )


def test_an_inner_doc_comment_atop_a_library_root_fails() -> None:
    text = "//! The crate.\n\npub fn a() {}\n"
    assert checked(FrozenOrderedDict.of({"src/lib.rs": text})) == failed(
        "src/lib.rs:1",
        why="doc comment",
    )


SAFE: Final = (
    "fn f() {\n"
    "    // SAFETY: g has no preconditions\n"
    "    // beyond its signature.\n"
    "    unsafe { g() };\n"
    "    // SAFETY: g has no preconditions.\n"
    "    let x = unsafe { g() };\n"
    "    // SAFETY: g has no preconditions.\n"
    "    h(x);\n"
    "    // also\n"
    "    // SAFETY: g has no preconditions.\n"
    "    unsafe { g() };\n"
    "}\n"
)


def test_a_safety_comment_passes_only_directly_before_an_unsafe_block() -> None:
    assert checked(FrozenOrderedDict.of({"a.rs": SAFE})) == failed(
        "a.rs:7",
        "a.rs:9",
        "a.rs:10",
    )


HEADER: Final = "// SPDX-License-Identifier: MIT\n// Copyright 2026 Someone\n"


def test_a_licence_header_further_down_fails() -> None:
    text = "fn f() {}\n" + HEADER
    assert checked(FrozenOrderedDict.of({"a.rs": text})) == failed(
        "a.rs:2",
        "a.rs:3",
    )


def test_a_licence_naming_comment_after_the_first_block_fails() -> None:
    text = "// note\n\n" + HEADER
    assert checked(FrozenOrderedDict.of({"a.rs": text})) == failed(
        "a.rs:1",
        "a.rs:3",
        "a.rs:4",
    )


def test_an_attribute_inside_a_rust_comment_is_reported_once() -> None:
    text = "fn f() {}\n// #[allow(x)] was here\n"
    assert checked(FrozenOrderedDict.of({"a.rs": text})) == failed("a.rs:2")


def test_an_attribute_inside_a_rust_string_is_not_reported() -> None:
    text = 'const A: &str = "#[allow(x)]";\n'
    assert checked(FrozenOrderedDict.of({"a.rs": text})) == (
        "All checks passed",
    )


@pytest.mark.parametrize(
    ("file", "text", "why"),
    FrozenList((
        ("a.rs", "fn f() {}\n// note\n", "comment"),
        ("a.rs", "fn f() {}\n/* note */\n", "comment"),
    )),
)
def test_a_comment_fails_by_file_and_line_with_the_fix(
    file: str,
    text: str,
    why: str,
) -> None:
    assert checked(FrozenOrderedDict.of({file: text})) == failed(
        f"{file}:2",
        why=why,
    )


@pytest.mark.parametrize(
    "text",
    FrozenList((
        'const A: &str = "// not a comment";\n',
        'const A: &str = r#"// not a comment"#;\n',
    )),
)
def test_a_comment_marker_inside_a_literal_passes(text: str) -> None:
    assert checked(FrozenOrderedDict.of({"a.rs": text})) == (
        "All checks passed",
    )


def test_a_licence_header_passes() -> None:
    assert checked(FrozenOrderedDict.of({"a.rs": HEADER + "fn f() {}\n"})) == (
        "All checks passed",
    )


def test_a_comment_exception_is_a_known_rule() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.rs", rule="comment"),
        "a.rs": "// x\n",
    })
    assert checked(texts) == ("All checks passed",)
