from pathlib import PurePosixPath
from typing import Final

import pytest
from librarian.core.process_inputs import CallOutcome
from standards_testkit.helpers import ok
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedSet
from std.result import Err

from checks.languages.syntax_report import Request, Source, decoded

RULES: Final = FrozenOrderedSet[str](("one", "two"))
TARGET: Final = PurePosixPath("a.ts")
REPORT: Final = (
    '{"path":"a.ts","language":"TypeScript","rules":["one","two"],'
    '"applied":["one"],"syntax":"parsed","findings":[]}'
)
FINDING: Final = (
    '{"file":"a.ts","ruleId":"one","message":"fix","range":'
    '{"start":{"line":0,"column":1},"end":{"line":0,"column":2}}}'
)


SUBJECT: Final = Request(
    language="TypeScript", argument=b'{"path":"a.ts","text":"x"}'
)


@pytest.mark.parametrize(
    ("before", "after"),
    FrozenList((
        ("a.ts", "else.ts"),
        ("TypeScript", "Rust"),
        ('"one","two"', '"one"'),
        ('"one","two"', '"one","one","two"'),
        ('"one","two"', '"one","two","three"'),
        ('["one"]', '["one","one"]'),
        ('["one"]', '["other"]'),
        ('"syntax":"parsed",', ""),
        ('"parsed"', '"maybe"'),
        ('"findings":[]', '"findings":null'),
        ('"findings":[]', '"findings":[{}]'),
        ('"findings":[]', '"extra":1,"findings":[]'),
        (
            '"findings":[]',
            '"findings":[' + FINDING.replace("a.ts", "b.ts") + "]",
        ),
        ('"findings":[]', '"findings":[' + FINDING.replace("one", "two") + "]"),
    )),
)
def test_an_unaccounted_report_is_rejected(before: str, after: str) -> None:
    data = REPORT.replace(before, after).encode()
    assert isinstance(
        decoded(data, path=TARGET, request=SUBJECT, rules=RULES), Err
    )


def test_encoding_and_incomplete_json_are_rejected() -> None:
    for data in (b"\xff", b"{}", b"", REPORT.encode() + b"{}"):
        assert isinstance(
            decoded(data, path=TARGET, request=SUBJECT, rules=RULES), Err
        )


def test_nonclean_matches_survive_validation() -> None:
    data = REPORT.replace("[]", f"[{FINDING}]").encode()
    answer = ok(decoded(data, path=TARGET, request=SUBJECT, rules=RULES))
    assert answer.outcome == CallOutcome.FINDINGS
    assert '"fix"' in answer.text


@pytest.mark.parametrize(
    ("text", "state", "expected"),
    FrozenList((
        ("x = 1", "parsed", CallOutcome.CLEAN),
        ("lazy import os", "lazyimports", CallOutcome.CLEAN),
        ("lazy from os import getcwd", "lazyimports", CallOutcome.CLEAN),
        ("lazy import os\ndef f(", "lazyimports", CallOutcome.INCOMPLETE),
        ("x = 1", "recovered", CallOutcome.INCOMPLETE),
        ("if", "parsed", CallOutcome.INCOMPLETE),
    )),
)
def test_python_clean_results_require_an_independent_parse(
    text: str,
    state: str,
    expected: CallOutcome,
) -> None:
    source = Source(path="a.py", text=text)
    rendered = ok(Json(Source, preserve_type=False).render(source))
    given = Request(language="Python", argument=rendered.encode())
    data = (
        REPORT
        .replace("a.ts", "a.py")
        .replace("TypeScript", "Python")
        .replace("parsed", state)
    )
    result = decoded(
        data.encode(), path=PurePosixPath("a.py"), request=given, rules=RULES
    )
    assert ok(result).outcome == expected


def test_recovery_never_certifies_other_languages() -> None:
    for state in FrozenList(("lazyimports", "recovered")):
        data = REPORT.replace("parsed", state).encode()
        answer = ok(decoded(data, path=TARGET, request=SUBJECT, rules=RULES))
        assert answer.outcome == CallOutcome.INCOMPLETE
