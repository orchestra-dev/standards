from json import dumps
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.markup import XmlElement
from checks.base.values import Finding, Outcome
from librarian.core.verification import ScopeName
from standards_testkit.helpers import ok
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.result import Err, Ok

from standards_python.languages.tool_reports import (
    Location,
    Position,
    RuffFinding,
    Span,
    line_of,
    ruff_violation,
    ruff_violations,
    type_findings,
)
from standards_python.rules.tool_output import (
    RuffViolation,
    case_durations,
    failed_case,
    failures,
    finding_line,
    junit_cases,
    lint_outcome,
    reported,
    ruff_finding,
)

ROOT: Final = Path("/work")
FOUND: Final = Finding(
    rule="E501",
    message="line too long",
    path=PurePosixPath("a.py"),
    line=3,
)
STALE: Final = Outcome(
    lines=FrozenList(("exceptions.toml: stale",)),
    status=1,
    findings=FrozenList((
        Finding(
            rule="exceptions",
            message="stale",
            path=PurePosixPath("exceptions.toml"),
        ),
    )),
)


def element(tag: str, *children: XmlElement, **attributes: str) -> XmlElement:
    return XmlElement(
        tag=tag,
        attributes=FrozenOrderedDict.of(attributes),
        children=FrozenList(children),
    )


def test_a_ruff_finding_names_its_code_path_and_row() -> None:
    found = ruff_finding(
        ruff_violation(
            ROOT,
            found=RuffFinding(
                code="E501",
                name="line-too-long",
                message="line too long",
                filename="/work/a.py",
                location=Location(row=3),
            ),
        ),
    )
    assert found == FOUND


def test_a_ruff_finding_without_a_code_or_location_is_a_syntax_error() -> None:
    found = ruff_finding(
        ruff_violation(
            ROOT,
            found=RuffFinding(
                code=None,
                name=None,
                message="bad",
                filename="src/b.py",
                location=None,
            ),
        ),
    )
    assert found == Finding(
        rule="invalid-syntax",
        message="bad",
        path=PurePosixPath("src/b.py"),
        line=None,
    )


def test_ruff_violations_decode_the_json_report() -> None:
    report = dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": "E501",
                "name": "line-too-long",
                "message": "line too long",
                "filename": "/work/a.py",
                "location": FrozenOrderedDict.of({"row": 3, "column": 8}),
            }),
        )),
        default=dict,
    )
    expected = RuffViolation(
        path=PurePosixPath("a.py"),
        line=3,
        column=8,
        code="E501",
        name="line-too-long",
        message="line too long",
    )
    assert ruff_violations(report, root=ROOT) == Ok((expected,))
    assert ruff_violations("[]", root=ROOT) == Ok(())
    assert isinstance(ruff_violations("{}", root=ROOT), Err)


def test_a_finding_line_names_its_place_rule_and_message() -> None:
    assert finding_line(FOUND) == "a.py:3: E501 line too long"


def test_reported_findings_keep_the_status_and_list_each_finding() -> None:
    assert reported(FrozenList((FOUND,)), status=1) == Outcome(
        lines=FrozenList(("a.py:3: E501 line too long",)),
        status=1,
        findings=FrozenList((FOUND,)),
    )
    assert reported(FrozenList(), status=-9) == Outcome(status=-9)


@pytest.mark.parametrize(("status", "merged"), FrozenList(((0, 1), (2, 2))))
def test_a_lint_outcome_adds_the_stale_exceptions_after_the_findings(
    status: int,
    merged: int,
) -> None:
    found = lint_outcome(FrozenList((FOUND,)), status=status, stale=STALE)
    assert found.lines == (
        "a.py:3: E501 line too long",
        "exceptions.toml: stale",
    )
    assert found.status == merged
    assert found.findings == (FOUND, *STALE.findings)


def test_a_lint_outcome_without_stale_exceptions_keeps_its_status() -> None:
    assert lint_outcome(FrozenList(), status=1, stale=Outcome()) == Outcome(
        status=1
    )


def test_a_diagnostic_line_counts_from_one() -> None:
    assert line_of(None) is None
    assert line_of(Span(start=Position(line=0))) == 1
    assert line_of(Span(start=Position(line=4))) == 5


def diagnostic(severity: str, **fields: object) -> OrderedMapping[str, object]:
    return FrozenOrderedDict.of({
        "file": "/work/src/a.py",
        "severity": severity,
        "message": "wrong type",
        **fields,
    })


def test_type_findings_keep_errors_and_warnings_with_their_rule() -> None:
    report = dumps(
        FrozenOrderedDict.of({
            "generalDiagnostics": FrozenList((
                diagnostic(
                    "error",
                    rule="reportArgumentType",
                    range=FrozenOrderedDict.of({
                        "start": FrozenOrderedDict.of({"line": 2}),
                    }),
                ),
                diagnostic("warning"),
                diagnostic("information"),
            )),
        }),
        default=dict,
    )
    assert ok(type_findings(report, root=ROOT)) == (
        Finding(
            rule="reportArgumentType",
            message="wrong type",
            path=PurePosixPath("src/a.py"),
            line=3,
        ),
        Finding(
            rule="types",
            message="wrong type",
            path=PurePosixPath("src/a.py"),
            line=None,
        ),
    )


@pytest.mark.parametrize(
    "report",
    FrozenList(("[]", "{}", '{"generalDiagnostics": {}}')),
)
def test_type_findings_refuse_a_report_of_another_shape(report: str) -> None:
    assert isinstance(type_findings(report, root=ROOT), Err)


FAILED: Final = element("failure", message="assert 1 == 2")
FAILING: Final = element(
    "testcase",
    FAILED,
    classname="tests.test_a",
    name="test_fails",
    file="tests/test_a.py",
    line="4",
)
PASSING: Final = element(
    "testcase",
    classname="tests.test_a",
    name="test_passes",
)
BROKEN: Final = element(
    "testcase",
    element("error"),
    classname="",
    name="tests.test_b",
)
SKIPPED: Final = element(
    "testcase",
    element("skipped", message="later"),
    name="s",
)
SUITE: Final = element("testsuite", PASSING, FAILING, element("properties"))
REPORT: Final = element(
    "testsuites",
    SUITE,
    BROKEN,
)


def test_testcases_are_found_at_any_depth_in_document_order() -> None:
    assert junit_cases(REPORT) == (PASSING, FAILING, BROKEN)
    assert junit_cases(PASSING) == (PASSING,)
    assert junit_cases(element("testsuite")) == ()


def test_parameter_times_add_up_before_rounding_and_keep_the_class() -> None:
    report = element(
        "testsuite",
        element(
            "testcase",
            name="test_add[1]",
            classname="tests.test_maths.Math",
            time="119.501",
            file="tests/test_maths.py",
        ),
        element(
            "testcase",
            name="test_add[2]",
            classname="tests.test_maths.Math",
            time="0.499",
            file="tests/test_maths.py",
        ),
        element(
            "testcase",
            name="test_add",
            classname="tests.test_maths",
            time="120.001",
            file="/work/tests/test_maths.py",
        ),
        element(
            "testcase",
            name="test_error",
            classname="tests.other",
            time="401",
            file="tests/test_maths.py",
        ),
        element("testcase", name="test_missing", time="402"),
    )
    assert FrozenOrderedDict(
        case_durations(ROOT, report=report)
    ) == FrozenOrderedDict((
        (ScopeName("tests/test_maths.py::Math::test_add"), 120),
        (ScopeName("tests/test_maths.py::test_add"), 121),
    ))


@pytest.mark.parametrize("invalid", FrozenList(("", "nan", "-10", "1.0.5")))
def test_partial_case_timings_leave_a_test_unmeasured(invalid: str) -> None:
    report = element(
        "testsuite",
        element("testcase", name="test_sum[1]", time="3", file="test_sum.py"),
        element(
            "testcase", name="test_sum[2]", time=invalid, file="test_sum.py"
        ),
    )
    assert not FrozenOrderedDict(case_durations(ROOT, report=report))


def test_a_failed_case_names_its_test_file_and_line() -> None:
    assert failed_case(ROOT, case=FAILING, outcome=FAILED) == Finding(
        rule="pytest:failure",
        message="tests.test_a::test_fails: assert 1 == 2",
        path=PurePosixPath("tests/test_a.py"),
        line=5,
    )


@pytest.mark.parametrize("line", FrozenList((None, "", "x4")))
def test_a_failed_case_without_a_numeric_line_or_file_has_neither(
    line: str | None,
) -> None:
    case = (
        element("testcase", name="test_x", line=line)
        if line is not None
        else element("testcase", name="test_x")
    )
    assert failed_case(ROOT, case=case, outcome=element("error")) == Finding(
        rule="pytest:error",
        message="test_x: ",
        path=None,
        line=None,
    )


def test_failures_are_the_failed_and_errored_cases_of_a_report() -> None:
    suite = element("testsuite", SKIPPED)
    assert FrozenList(failures(ROOT, report=suite)) == ()
    assert FrozenList(failures(ROOT, report=REPORT)) == (
        failed_case(ROOT, case=FAILING, outcome=FAILED),
        Finding(
            rule="pytest:error",
            message="tests.test_b: ",
            path=None,
            line=None,
        ),
    )
