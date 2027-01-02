from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.values import Failed, Finding, Reason, Verdict
from checks.plan.selection import Selection
from checks.runtime.markup import decode_xml
from checks.runtime.runner import defer
from standards_rust.rules.attribution import Evidence, passed
from standards_testkit.helpers import ok
from standards_testkit.runner import (
    FakeLanguage,
    batch,
    checkout,
    recorded,
    run_fake,
)
from std.collections import FrozenList, OrderedSequence
lazy from checks.plan.declaration import Context

from tests.test_attribution import METADATA
from tests.texts import read_metadata

SELECTED: Final = ("proto", "client", "home", "app")


NEXTEST: Final = (
    '<testsuites name="nextest-run">'
    '<testsuite name="proto"><testcase name="tests::round_trip"/></testsuite>'
    '<testsuite name="client::wire"><testcase name="tests::encodes">'
    '<failure message="no"/></testcase></testsuite>'
    '<testsuite name="home"><testcase name="tests::waits">'
    '<error message="no"/></testcase></testsuite>'
    '<testsuite name="app"><testcase name="tests::flaky">'
    '<flakyFailure message="no"/></testcase></testsuite>'
    "</testsuites>"
)


@defer
def nextest(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
    tests = ok(decode_xml(NEXTEST))
    metadata = read_metadata(METADATA)
    credited = ok(
        passed(
            "test",
            status="1",
            evidence=Evidence(tests=tests),
            selected=selected,
            metadata=metadata,
        ),
    )
    finding = Finding(rule="test", message="client::wire tests::encodes failed")
    return Verdict(
        status=Failed(reason=Reason(text="2 tests failed", fix="fix them")),
        findings=FrozenList(finding),
        passed=credited,
    )


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return checkout(tmp_path)


def test_a_failed_batch_over_the_corpus_fails_its_one_unit_and_records_nothing(
    work: Path,
) -> None:
    fake = FakeLanguage(
        declared=FrozenList(batch("test", step=nextest)),
        language="rust",
        folders=FrozenList.of(SELECTED),
    )
    found = run_fake(work, fake=fake)
    assert FrozenList.of(found.statuses()) == (("test", ".", "failed"),)
    [whole] = found.checks
    assert whole.reason == Reason(text="2 tests failed", fix="fix them")
    assert FrozenList.of(whole.findings) == (
        Finding(rule="test", message="client::wire tests::encodes failed"),
    )
    assert not recorded(work)
    assert (found.status, found.run.status) == (1, "failed")
    again = run_fake(work, fake=fake, selection=Selection(mode="verify"))
    assert FrozenList.of(again.missing()) == ("rust test",)
