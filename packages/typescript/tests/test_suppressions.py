lazy from collections.abc import Iterator

import pytest
from checks.base.exceptions import ExceptedSources, Exceptions, Issue
from checks.languages.policies import sources_of
from standards_testkit.fixes import assert_each_names_the_fix
from standards_testkit.helpers import load
from standards_typescript.languages.typescript import STANDARD_POLICY
from standards_typescript.rules.policy import (
    is_suppression,
    parse,
    suppressions,
)
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from tests.web_fixtures import web_fixture


def silences(marker: str, tool: str) -> str:
    return (
        f"`{marker}` silences {tool}; fix: change the code so {tool} passes,"
        " or, if the rule can't apply, an exception for that rule with its"
        " reason"
    )


def found(
    texts: OrderedMapping[str, str],
    exceptions: Exceptions,
) -> FrozenList[Issue]:
    sources = sources_of(STANDARD_POLICY, texts=texts)
    issues = FrozenList.of(
        suppressions(
            ExceptedSources(
                parsed=sources,
                exceptions=exceptions,
            ),
        ),
    )
    assert_each_names_the_fix(issues)
    return issues


def markers(text: str) -> Iterator[tuple[int, str]]:
    return (
        (comment.line, comment.text)
        for comment in parse("a.ts", text=text).comments
        if is_suppression(comment)
    )


@pytest.mark.parametrize(
    "line",
    FrozenList(
        "/* @ts-ignore */",
        "// @ts-expect-error",
        "//@ts-nocheck",
        "// Stryker disable all",
        "// Stryker restore all",
        "/* c8 ignore next */",
        "/* istanbul ignore next */",
        "/* node:coverage ignore next */",
        "// prettier-ignore",
    ),
)
def test_typescript_markers(line: str) -> None:
    text = web_fixture("test_suppressions/padded-comment-template.ts").replace(
        "__COMMENT__", f"  {line}  "
    )
    assert FrozenList.of(markers(text)) == ((2, line),)


@pytest.mark.parametrize("linter", FrozenList("oxlint", "eslint"))
@pytest.mark.parametrize(
    "form",
    FrozenList("disable", "enable", "disable-line", "disable-next-line"),
)
@pytest.mark.parametrize(
    ("opening", "closing"),
    FrozenList(("// ", ""), ("/* ", " */")),
    ids=FrozenList("line", "block"),
)
def test_typescript_markers_find_lint_disable_comments(
    linter: str,
    form: str,
    opening: str,
    closing: str,
) -> None:
    line = f"{opening}{linter}-{form} no-console{closing}"
    text = web_fixture("test_suppressions/padded-comment-template.ts").replace(
        "__COMMENT__", f"  {line}  "
    )
    assert FrozenList.of(markers(text)) == ((2, line),)


def test_typescript_markers_ignore_biome_ignore() -> None:
    text = "// biome-ignore lint: x\n/* biome-ignore lint: x */\n"
    assert FrozenList.of(markers(text)) == ()


def test_typescript_markers_need_a_comment() -> None:
    text = web_fixture("test_suppressions/text.ts")
    assert FrozenList.of(markers(text)) == ()


def test_typescript_suppressions_skip_other_files() -> None:
    texts = FrozenOrderedDict.of({
        "a.py": "x = 1  # noqa\n",
        "b.ts": "// oxlint-disable-next-line x\n",
    })
    assert found(texts, load(None)) == (
        Issue(
            location="b.ts:1",
            message=silences("// oxlint-disable-next-line x", "oxlint"),
        ),
    )


@pytest.mark.parametrize(
    ("file", "comment", "tool"),
    FrozenList(
        ("a.ts", "// @ts-expect-error", "tsc"),
        ("a.ts", "// Stryker disable all", "Stryker"),
        ("a.ts", "/* c8 ignore next */", "coverage"),
        ("a.ts", "/* istanbul ignore next */", "coverage"),
        ("a.ts", "// eslint-disable no-console", "oxlint"),
        ("a.ts", "// prettier-ignore", "oxfmt"),
    ),
)
def test_a_suppression_names_the_tool_it_silences(
    file: str,
    comment: str,
    tool: str,
) -> None:
    texts = FrozenOrderedDict.of({file: f"x\n{comment}\n"})
    assert found(texts, load(None)) == (
        Issue(location=f"{file}:2", message=silences(comment, tool)),
    )
