import pytest
from checks.base.exceptions import ExceptedSources, Exceptions, Issue
from checks.languages.policies import sources_of
from standards_testkit.fixes import assert_each_names_the_fix
from standards_testkit.helpers import load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from standards_python.languages.python import STANDARD_POLICY
from standards_python.rules.policy import is_suppression, parse, suppressions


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
    issues = FrozenList(
        suppressions(
            ExceptedSources(
                parsed=sources,
                exceptions=exceptions,
            ),
        ),
    )
    assert_each_names_the_fix(issues)
    return issues


def markers(text: str) -> OrderedSequence[tuple[int, str]]:
    return FrozenList(
        (comment.line, comment.text)
        for comment in parse("a.py", text=text).comments
        if is_suppression(comment)
    )


@pytest.mark.parametrize(
    "comment",
    FrozenList((
        "# noqa",
        "# noqa: E501",
        "#ruff: noqa",
        "# type: ignore",
        "# type:ignore[x]",
        "# pyright: ignore",
        "# basedpyright: ignore",
        "# pragma: no cover",
        "# pragma: no mutate",
        "# fmt: off",
        "# fmt: skip",
        "# isort: skip",
        "# NOQA",
        "# scbc ignore[for-range-len]",
        "# scbc boundary",
    )),
)
def test_python_markers_find_suppressions(comment: str) -> None:
    text = f"x = 1\ny = 2  {comment}  \n"
    assert markers(text) == ((2, comment),)


@pytest.mark.parametrize(
    "text",
    FrozenList((
        'x = "# noqa"\n',
        'x = "# scbc boundary"\n',
        "scbc = 1\n",
        "# noqanot\n",
        "# a plain comment\n",
        "# pragma: no branch\n",
        "x = (\n",
        "def f(:\n    pass\n",
    )),
)
def test_python_markers_ignore_other_text(text: str) -> None:
    assert markers(text) == ()


def test_python_suppressions_skip_other_files() -> None:
    texts = FrozenOrderedDict.of({
        "a.py": "x = 1  # noqa\n",
        "b.ts": "// oxlint-disable-next-line x\n",
        "notes.txt": "# noqa\n",
        "c.py": "x = 1  # noqa\n",
    })
    assert found(texts, load(None)) == (
        Issue(location="a.py:1", message=silences("# noqa", "ruff")),
        Issue(location="c.py:1", message=silences("# noqa", "ruff")),
    )


@pytest.mark.parametrize(
    ("file", "comment", "tool"),
    FrozenList((
        ("a.py", "# noqa: E501", "ruff"),
        ("a.py", "# NOQA", "ruff"),
        ("a.py", "#ruff: noqa", "ruff"),
        ("a.py", "# type: ignore", "basedpyright"),
        ("a.py", "# basedpyright: ignore", "basedpyright"),
        ("a.py", "# pragma: no cover", "coverage"),
        ("a.py", "# pragma: no mutate", "mutmut"),
        ("a.py", "# fmt: skip", "ruff format"),
        ("a.py", "# isort: skip", "ruff"),
        ("a.py", "# scbc ignore[for-range-len]", "scb-check"),
        ("a.py", "# scbc boundary", "scb-check"),
    )),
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
