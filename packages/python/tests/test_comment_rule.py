from typing import Final
lazy from collections.abc import Mapping

import pytest
from checks.rules.repository.policy import Policy
from standards_python.rules.drift import PYTHON
from standards_testkit.helpers import entry, lines, posix_paths
from std.collections import FrozenList, FrozenOrderedDict

from tests.texts import policy_run

STD: Final = "C:/standards"
RESHAPE: Final = (
    "fix: name, type or restructure the code so it needs none,"
    " or, if it explains what we can't reshape, a `comment` exception with"
    " its reason"
)


def checked(texts: Mapping[str, str]) -> FrozenList[str]:
    files = FrozenList(path for path in texts if path != "exceptions.toml")
    return lines(
        policy_run(
            Policy(
                configuration=PYTHON, standards=STD, files=posix_paths(files)
            ),
            texts,
        ),
    )


def failed(*places: str, why: str = "comment") -> FrozenList[str]:
    return FrozenList((
        *(f"{place}: {why}; {RESHAPE}" for place in places),
        f"Found {len(places)} issues",
    ))


def test_a_comment_exception_passes_every_comment_of_its_path() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/*.py", rule="comment"),
        "src/a.py": '"""Doc."""\n# note\n',
        "b.py": "# note\n",
    })
    assert checked(texts) == failed("b.py:1")


def test_a_comment_exception_without_a_reason_fails() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.py", rule="comment", reason=" "),
        "a.py": "x = 1\n",
    })
    assert checked(texts) == (
        (
            "exceptions.toml: exception 1 needs a path, a rule and a reason;"
            " fix: give it a non-empty `path`, `rule` and `reason`"
        ),
        "Found 1 issues",
    )


def test_a_licence_header_ends_at_the_first_line_holding_code() -> None:
    text = "# SPDX-License-Identifier: MIT\nimport os  # x\n"
    assert checked(FrozenOrderedDict.of({"a.py": text})) == failed("a.py:2")


def test_a_docstring_naming_copyright_is_no_licence_header() -> None:
    text = '"""Copyright 2026 Someone."""\n'
    assert checked(FrozenOrderedDict.of({"a.py": text})) == failed(
        "a.py:1",
        why="docstring",
    )


def test_a_python_type_comment_fails_naming_annotations() -> None:
    text = "def f(a):\n    # type: (int) -> None\n    return a\n"
    assert checked(FrozenOrderedDict.of({"a.py": text})) == (
        "a.py:2: type comment; fix: use an annotation",
        "Found 1 issues",
    )


def test_a_knip_tag_outside_typescript_passes() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.py", rule="comment"),
        "a.py": "# @public\n",
    })
    assert checked(texts) == ("All checks passed",)


@pytest.mark.parametrize(
    ("file", "text", "why"),
    FrozenList((
        ("a.py", "x = 1\n# note\n", "comment"),
        ("a.py", 'def f():\n    """Note."""\n', "docstring"),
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


def test_a_licence_header_passes() -> None:
    assert checked(
        FrozenOrderedDict.of({
            "a.py": "#!/usr/bin/env python\n# Copyright 2026 Someone\nx = 1\n",
        }),
    ) == ("All checks passed",)


def test_a_comment_exception_is_a_known_rule() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.py", rule="comment"),
        "a.py": "// x\n",
    })
    assert checked(texts) == ("All checks passed",)


def test_a_suppression_is_reported_once_as_a_suppression() -> None:
    assert checked(FrozenOrderedDict.of({"a.py": "x = 1  # noqa\n"})) == (
        (
            "a.py:1: `# noqa` silences ruff; fix: change the code so"
            " ruff passes, or, if the rule can't apply, an exception for that"
            " rule with its reason"
        ),
        "Found 1 issues",
    )
