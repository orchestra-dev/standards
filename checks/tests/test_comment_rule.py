import re
lazy from collections.abc import Iterable

import pytest
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.comments import Attribute, Comment, Source
from checks.base.exceptions import Issue
from checks.rules.repository.comment_rule import RESHAPE, file_issues, reshaped
from checks.rules.repository.record_formats import record_format_issues
from checks.rules.repository.suppressions import (
    attribute_lints,
    marker_issues,
    used_attributes,
)


def source(text: str, docstring: int = 0) -> Source:
    found = (
        Comment(line=number, kind="docstring", text=line)
        if number == docstring
        else Comment(line=number, kind="line", text=line[line.index("#") :])
        for number, line in enumerate(text.splitlines(), 1)
        if number == docstring or ("#" in line and not line.startswith("#!"))
    )
    return Source(text=text, comments=FrozenList.of(found))


def failed(found: Source) -> FrozenList[Issue]:
    kept = FrozenList.of(c for c in found.comments if "keep" in c.text)
    failures = FrozenOrderedDict.of_pairs(
        (comment, reshaped(comment, documentation="doc"))
        for comment in found.comments
    )
    return FrozenList.of(
        file_issues("a", source=found, kept=kept, failures=failures),
    )


@pytest.mark.parametrize(
    ("text", "lines"),
    FrozenList(
        ("# Copyright 2026 A\n# more\nx\n", ()),
        ("\n#!/bin/sh\n# Copyright 2026 A\n", ("a:3",)),
        ("#!/bin/sh\n# SPDX-License-Identifier: MIT\nx\n", ()),
        ("x\n# Copyright 2026 A\n", ("a:2",)),
        ("# note\n\n# Copyright 2026 A\n", ("a:1", "a:3")),
        ("# Copyright 2026 A\nx  # tail\n", ("a:2",)),
        ("# plain\n# header\nx\n", ("a:1", "a:2")),
        ("# keep\n# drop\n", ("a:2",)),
    ),
)
def test_a_licence_header_and_kept_comments_pass(
    text: str,
    lines: Iterable[str],
) -> None:
    assert FrozenList.of(
        issue.location for issue in failed(source(text))
    ) == FrozenList.of(lines)


def test_a_comment_fails_with_the_failure_its_reader_names() -> None:
    [docstring] = failed(source('"""Copyright 2026 A."""\n', 1))
    [comment] = failed(source("x\n# Copyright 2026 A\n"))
    assert docstring == Issue(
        location="a:1",
        message=f"doc; {RESHAPE}",
        rule="comment",
    )
    assert comment == Issue(
        location="a:2",
        message=f"comment; {RESHAPE}",
        rule="comment",
    )


def test_a_doc_comment_is_reshaped_as_documentation() -> None:
    assert reshaped(
        Comment(line=1, kind="doc", text="/// x"),
        documentation="doc comment",
    ) == (f"doc comment; {RESHAPE}")


def test_record_format_lines_are_reported_once_in_order() -> None:
    lines = FrozenOrderedDict.of({
        "a": FrozenList(3, 1, 3),
        "b": FrozenList(2),
    })
    issues = record_format_issues(lines)
    assert FrozenList.of(issue.location for issue in issues) == (
        "a:1",
        "a:3",
        "b:2",
    )


def test_a_marker_names_the_tool_it_silences() -> None:
    tools = FrozenOrderedDict.of({
        re.compile(r"# off"): "first",
        re.compile(r"# skip"): "second",
    })
    marked = FrozenOrderedDict.of({
        "a": FrozenList(Comment(line=2, kind="line", text="# skip")),
    })
    [issue] = marker_issues(tools, markers=marked)
    assert issue.location == "a:2"
    assert issue.message.startswith("`# skip` silences second; fix: ")


def test_attribute_lints_drop_reasons() -> None:
    arguments = '(clippy::a, b , reason = "x, \\" y")'
    assert FrozenList.of(attribute_lints(arguments)) == ("clippy::a", "b")
    assert FrozenList.of(attribute_lints("()")) == ()


def test_used_attributes_are_the_lints_each_expect_names() -> None:
    attributes = FrozenList(
        Attribute(line=1, name="expect", arguments='(a, b, reason = "x")'),
        Attribute(line=2, name="allow", arguments="(c)"),
    )
    sources = FrozenOrderedDict.of({
        "a.rs": Source(text="", comments=FrozenList(), attributes=attributes),
    })
    assert FrozenList.of(used_attributes(sources)) == (
        ("a.rs", "a"),
        ("a.rs", "b"),
    )
