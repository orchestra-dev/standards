from dataclasses import asdict, replace
from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from librarian.core.keys import Key
from standards_testkit.fakes import Spy
from standards_testkit.helpers import decode_json
from std.codec import as_type, json
from std.collections import FrozenList
from std.result import Err
lazy from std.collections import OrderedSequence

from checks.base.values import Finding, Reason, ScopeName, Skipped
from checks.plan.results import (
    CheckResult,
    Judged,
    Kind,
    Logged,
    Recorded,
    Status,
    exit_code,
    run_status,
)
from checks.plan.stream import (
    CheckLine,
    Indexing,
    RunResult,
    check_line,
)
from checks.runtime.stream import emit

SKIPPED: Final = (
    '{"language":"rust","kind":"check","check":"unused-dependencies",'
    '"scope":".","key":"3f9c","status":"skipped",'
    '"reason":{"text":"cargo-machete not installed",'
    '"fix":"install cargo-machete"},"logged":null,"findings":[],'
    '"record":"check"}'
)


def check(status: Status, *findings: Finding) -> CheckLine:
    return CheckLine(
        language="rust",
        kind="check",
        check="unused-dependencies",
        scope=ScopeName("."),
        key="3f9c",
        status=status,
        reason=Reason(
            text="cargo-machete not installed",
            fix="install cargo-machete",
        ),
        logged=None,
        findings=FrozenList(findings),
    )


def compact(record: CheckLine) -> str:
    return dumps(asdict(record), separators=(",", ":"), default=str)


def test_a_check_result_is_the_json_line_of_the_decision() -> None:
    assert compact(check("skipped")) == SKIPPED
    decoded = decode_json(SKIPPED, schema=CheckLine)
    assert compact(decoded) == SKIPPED
    assert isinstance(decoded.findings, FrozenList)


def test_a_judged_result_writes_its_status_and_reason_as_the_line() -> None:
    judged = CheckResult(
        kind="check",
        language="rust",
        check="unused-dependencies",
        scope=ScopeName("."),
        keys=FrozenList((Key("3f9c"),)),
        decision=Judged(
            status=Skipped(
                reason=Reason(
                    text="cargo-machete not installed",
                    fix="install cargo-machete",
                ),
            ),
        ),
        findings=FrozenList(),
    )
    assert compact(check_line(judged)) == SKIPPED


@pytest.mark.parametrize("origin", FrozenList(("check", "command")))
@pytest.mark.parametrize(
    ("keys", "key"),
    FrozenList((
        (FrozenList[Key](), None),
        (FrozenList((Key("3f9c"),)), "3f9c"),
        (FrozenList((Key("b"), Key("a"))), "b a"),
    )),
)
def test_the_origin_is_independent_of_the_key_and_decision(
    origin: Kind,
    keys: OrderedSequence[Key],
    key: str | None,
) -> None:
    result = CheckResult(
        kind=origin,
        language="rust",
        check="unused-dependencies",
        scope=ScopeName("."),
        keys=FrozenList(keys),
        decision=Recorded(),
        findings=FrozenList(),
    )
    expected = replace(check("recorded"), kind=origin, key=key, reason=None)
    assert check_line(result) == expected
    assert (
        decode_json(compact(check_line(result)), schema=CheckLine) == expected
    )


def test_a_finding_keeps_its_place_in_the_line() -> None:
    finding = Finding(
        rule="doc-links",
        message="broken link",
        path=PurePosixPath("README.md"),
        line=3,
    )
    line = compact(
        check(
            "failed",
            finding,
            Finding(rule="mode", message="not executable"),
        ),
    )
    assert (
        '"findings":[{"rule":"doc-links","message":"broken link",'
        '"path":"README.md","line":3},{"rule":"mode",'
        '"message":"not executable","path":null,"line":null}]'
    ) in line
    assert FrozenList(decode_json(line, schema=CheckLine).findings) == (
        finding,
        Finding(rule="mode", message="not executable"),
    )


def test_a_field_the_record_does_not_declare_is_an_error() -> None:
    assert isinstance(
        json.decode(
            SKIPPED.replace("{", '{"extra":1,', 1),
        )
        >> as_type[CheckLine],
        Err,
    )


def test_the_record_field_marks_a_check_line() -> None:
    assert isinstance(
        json.decode(
            SKIPPED.replace('"record":"check"', '"record":"run"'),
        )
        >> as_type[CheckLine],
        Err,
    )


def test_a_check_that_ran_has_a_log_and_its_seconds() -> None:
    logged = Logged(log="/logs/lint.log", seconds=1.5)
    ran = replace(check("passed"), logged=logged)
    assert compact(decode_json(compact(ran), schema=CheckLine)) == compact(ran)
    assert isinstance(
        json.decode(
            SKIPPED.replace('"logged":null', '"logged":{"log":"/logs/a.log"}'),
        )
        >> as_type[CheckLine],
        Err,
    )


def test_a_run_result_closes_the_stream_as_the_decision_writes_it() -> None:
    line = (
        '{"status":"passed","errors":[],"logs":"/logs/run",'
        '"indexing":{"refreshes":2,"seconds":3.5},"record":"run"}\n'
    )
    written = Spy[str]()

    emit(
        written.record,
        record=RunResult(
            status="passed",
            errors=FrozenList(),
            logs="/logs/run",
            indexing=Indexing(refreshes=2, seconds=3.5),
        ),
    )
    emit(written.record, record=check("skipped"))
    assert written.seen() == (line, f"{SKIPPED}\n")
    decoded = decode_json(line, schema=RunResult)
    assert decoded.record == "run"
    assert isinstance(decoded.errors, FrozenList)


@pytest.mark.parametrize(
    ("statuses", "errors", "status", "code"),
    FrozenList((
        ((), (), "passed", 0),
        (("passed", "flaky", "recorded", "skipped"), (), "passed", 0),
        (("passed", "failed"), (), "failed", 1),
        (("unproven", "recorded"), (), "failed", 1),
        (("passed",), ("no such check",), "error", 2),
        (("failed",), ("no such check",), "error", 2),
    )),
)
def test_the_run_fails_on_a_failed_or_unproven_check_and_errs_on_an_error(
    statuses: Iterable[Status],
    errors: Iterable[str],
    status: str,
    code: int,
) -> None:
    found = run_status(statuses, errors=FrozenList(errors))
    assert found == status
    assert exit_code(found) == code
