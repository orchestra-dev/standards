from pathlib import Path

from std import runtime
from std.result import Err, Ok

from checks.base.values import Failed, Reason, Verdict
from checks.languages.tools import report_text


def test_a_report_keeps_text_around_invalid_bytes(tmp_path: Path) -> None:
    report = tmp_path / "report.jsonl"
    _ = report.write_bytes(b"one \xff two")
    assert (report_text(report) > runtime.run) == Ok(
        "one \N{REPLACEMENT CHARACTER} two"
    )


def test_an_absent_report_fails_the_check(tmp_path: Path) -> None:
    report = tmp_path / "report.jsonl"
    match report_text(report) > runtime.run:
        case Err(Verdict(status=Failed(reason=Reason(text=text)))):
            assert str(report) in text
        case found:
            raise AssertionError(found)
