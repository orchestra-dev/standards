from pathlib import Path

import pytest
from checks.plan.briefs import Assignment, IssueId, Section, Ticket, rendered
from checks.plan.declaration import Finished
from checks.runtime.briefs import deliver, prepare
from standards_testkit.helpers import ok
from standards_testkit.shells import faked, shell
from std.collections import FrozenList
from std.record import amend, to
from std.result import Err
from std.runtime import run
lazy from checks.plan.declaration import Invocation
lazy from std.collections import OrderedSequence

from tests.brief_data import (
    ACCEPTANCE,
    DONE,
    GOAL,
    LANE,
    TARGET,
    TICKET,
    payload,
)


def test_the_role_and_revision_are_in_the_same_brief_as_the_issue() -> None:
    brief = ok(rendered(LANE, ticket=TICKET, revision="r1"))
    assert TARGET in brief.markdown
    assert ACCEPTANCE in brief.markdown
    assert brief.markdown.index(ACCEPTANCE) < brief.markdown.index(TARGET)
    assert "integrator" in brief.markdown
    assert "r1" in brief.markdown
    assert "narrow checks" in brief.markdown
    assert "Leave the full run to the merge queue" in brief.markdown
    assert "checks verify" in brief.markdown
    assert "Librarian" in brief.markdown
    assert "Stop at push" in brief.markdown
    assignment = amend(LANE, to(Assignment, role="worker"))
    worker = ok(rendered(assignment, ticket=TICKET, revision="r1"))
    assert worker.markdown != brief.markdown
    assert worker.name != brief.name
    assert "checks verify" not in worker.markdown


@pytest.mark.parametrize(
    "sections",
    FrozenList((
        (DONE,),
        (GOAL,),
        (DONE, GOAL, GOAL),
        (DONE, amend(GOAL, to(Section, text=" "))),
        (GOAL, amend(DONE, to(Section, text="\t"))),
    )),
)
def test_one_nonempty_target_and_acceptance_are_required(
    sections: OrderedSequence[Section],
) -> None:
    ticket = amend(TICKET, to(Ticket, sections=FrozenList(sections)))
    result = rendered(
        LANE,
        ticket=ticket,
        revision="r",
    )
    assert isinstance(result, Err)


def test_a_different_issue_and_missing_revision_are_refused() -> None:
    other = amend(LANE, to(Assignment, issue=IssueId("1452")))
    assert isinstance(
        rendered(other, ticket=TICKET, revision="r1"),
        Err,
    )
    assert isinstance(rendered(LANE, ticket=TICKET, revision=""), Err)


def test_refuse_before_any_write_when_home_reports_no_target(
    tmp_path: Path,
) -> None:
    def read(call: Invocation) -> Finished:
        assert call.argv == ("home", "issue", "show", "demo", "1451", "--json")
        return Finished(status=0, stdout=payload(FrozenList((DONE,))))

    given = shell(tmp_path, tools=faked(read))
    found = prepare(given, assignment=LANE) > run
    assert isinstance(found, Err)
    assert "Deletion target" in found.error.message
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("body", FrozenList((b"{}", b"invalid", b"\xff")))
def test_malformed_home_data_does_not_start_a_lane(
    tmp_path: Path,
    body: bytes,
) -> None:
    def read(_: Invocation) -> Finished:
        return Finished(status=0, stdout=body)

    given = shell(tmp_path, tools=faked(read))
    assert isinstance((prepare(given, assignment=LANE) > run), Err)


def test_a_different_file_prevents_publication(tmp_path: Path) -> None:
    def not_reached(_: Invocation) -> Finished:
        pytest.fail("the issue must stay untouched")

    destination = tmp_path / "brief.md"
    _ = destination.write_bytes(b"another brief")
    prepared = ok(rendered(LANE, ticket=TICKET, revision="r1"))
    given = shell(tmp_path, tools=faked(not_reached))
    result = (
        deliver(
            given,
            brief=prepared,
            output=destination,
        )
        > run
    )
    assert isinstance(result, Err)
    assert destination.read_bytes() == b"another brief"


def test_retry_rejects_a_link_even_to_an_identical_file(tmp_path: Path) -> None:
    def not_reached(_: Invocation) -> Finished:
        pytest.fail("the issue must stay untouched")

    destination = tmp_path / "brief.md"
    prepared = ok(rendered(LANE, ticket=TICKET, revision="r1"))
    original = tmp_path / "other.md"
    _ = original.write_bytes(prepared.markdown.encode())
    destination.symlink_to(original)
    given = shell(tmp_path, tools=faked(not_reached))
    result = (
        deliver(
            given,
            brief=prepared,
            output=destination,
        )
        > run
    )
    assert isinstance(result, Err)
    assert destination.is_symlink()
