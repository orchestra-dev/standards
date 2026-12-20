from pathlib import PurePosixPath
from typing import Literal

import pytest
from checks.base.comments import Comment, ParseStatus
from checks.base.exceptions import ExceptedSources, Issue
from checks.languages.policies import sources_of
from checks.rules.repository.policy import is_source
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict

from standards_typescript.languages.typescript import STANDARD_POLICY
from standards_typescript.rules.drift import TYPESCRIPT
from standards_typescript.rules.policy import parse, suppressions
from tests.web_fixtures import web_fixture


def found(file: str, text: str) -> FrozenList[Comment]:
    return parse(file, text=text).comments


@pytest.mark.parametrize(
    ("file", "expected"),
    FrozenList((
        (PurePosixPath("a.ts"), "source"),
        (PurePosixPath("a.tsx"), "source"),
        (PurePosixPath("a.mts"), "source"),
        (PurePosixPath("a.cts"), "source"),
        (PurePosixPath("a.js"), "source"),
        (PurePosixPath("a.jsx"), "source"),
        (PurePosixPath("a.mjs"), "source"),
        (PurePosixPath("a.json"), "other"),
    )),
)
def test_is_source(
    file: PurePosixPath,
    *,
    expected: Literal["source", "other"],
) -> None:
    assert is_source(TYPESCRIPT, file=file) is (expected == "source")


@pytest.mark.parametrize(
    "literal",
    FrozenList((
        '"// not a comment"',
        "'/* not a comment */'",
        "`// not ${a} a comment */`",
        "/\\/\\/ not a comment/",
    )),
)
def test_typescript_literals_hold_no_comments(literal: str) -> None:
    text = web_fixture(
        "test_sources/typescript-literals-hold-no-comments-template.ts"
    ).replace("__VALUE__", literal)
    assert found("a.tsx", text) == (
        Comment(line=1, kind="line", text="// real"),
    )


def test_typescript_comment_kinds() -> None:
    text = web_fixture("test_sources/text.tsx")
    assert found("a.tsx", text) == (
        Comment(line=1, kind="doc", text="/** Doc. */"),
        Comment(line=2, kind="block", text="/* block */"),
        Comment(line=3, kind="block", text="/**/"),
    )


def test_a_lint_disable_inside_a_typescript_string_is_no_suppression() -> None:
    texts = FrozenOrderedDict.of({
        "a.ts": web_fixture(
            "test_sources/a-lint-disable-inside-a-typescript-string-is-no-suppression.ts"
        ),
    })
    assert FrozenList(
        suppressions(
            ExceptedSources(
                parsed=sources_of(STANDARD_POLICY, texts=texts),
                exceptions=load(None),
            ),
        ),
    ) == (
        Issue(
            location="a.ts:2",
            message=(
                "`// eslint-disable` silences oxlint; fix: change the code so"
                " oxlint passes, or, if the rule can't apply, an exception for"
                " that rule with its reason"
            ),
        ),
    )


def test_a_typescript_type_assertion_is_no_comment() -> None:
    text = web_fixture("test_sources/text-2.ts")
    assert found("a.ts", text) == (
        Comment(line=2, kind="line", text="// real"),
    )


def test_a_tsx_file_parses_jsx_and_a_ts_file_type_assertions() -> None:
    jsx = parse(
        "a.tsx",
        text=web_fixture(
            "test_sources/a-tsx-file-parses-jsx-and-a-ts-file-type-assertions-jsx.tsx"
        ),
    )
    assertion = parse(
        "a.ts",
        text=web_fixture(
            "test_sources/a-tsx-file-parses-jsx-and-a-ts-file-type-assertions.ts"
        ),
    )
    invalid = parse(
        "a.ts",
        text=web_fixture(
            "test_sources/a-tsx-file-parses-jsx-and-a-ts-file-type-assertions-jsx.tsx"
        ),
    )
    assert jsx.parse_status is ParseStatus.COMPLETE
    assert assertion.parse_status is ParseStatus.COMPLETE
    assert invalid.parse_status is ParseStatus.PARTIAL
