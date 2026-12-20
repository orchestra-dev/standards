from dataclasses import replace
from pathlib import Path
from typing import Final

import pytest
from standards_testkit.helpers import ok
from standards_testkit.shells import faked, shell
from std.codec import as_type, json
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err
lazy from standards_testkit.shells import Faked
lazy from std.collections import OrderedSequence

from checks.cli import commanded
from checks.plan.briefs import Assignment, IssueId, Section, Ticket, rendered
from checks.plan.declaration import Finished, SeparateStreams
from checks.runtime.briefs import Canvas, deliver, prepare
lazy from checks.plan.declaration import Invocation

LANE: Final = Assignment(
    project="demo", issue=IssueId("1451"), role="integrator"
)
TARGET: Final = "Delete the duplicate ledger in the game."
ACCEPTANCE: Final = "Replay all recorded transitions at landing."
GOAL: Final = Section(heading="Deletion target", text=TARGET)
DONE: Final = Section(heading="Acceptance", text=ACCEPTANCE)
TICKET: Final = Ticket(
    id=LANE.issue, title="Load the room once", sections=FrozenList((DONE, GOAL))
)


def test_the_role_and_revision_are_in_the_same_brief_as_the_issue() -> None:
    brief = ok(rendered(LANE, ticket=TICKET, revision="r1"))
    assert TARGET in brief.markdown
    assert ACCEPTANCE in brief.markdown
    assert brief.markdown.index(ACCEPTANCE) < brief.markdown.index(TARGET)
    assert "integrator" in brief.markdown
    assert "r1" in brief.markdown
    assert "narrow checks" in brief.markdown
    assert "limits" in brief.markdown
    assert "Stop at push" in brief.markdown
    worker = ok(
        rendered(replace(LANE, role="worker"), ticket=TICKET, revision="r1")
    )
    assert worker.markdown != brief.markdown
    assert worker.name != brief.name


@pytest.mark.parametrize(
    "sections",
    FrozenList((
        (DONE,),
        (GOAL,),
        (DONE, GOAL, GOAL),
        (DONE, replace(GOAL, text=" ")),
        (GOAL, replace(DONE, text="\t")),
    )),
)
def test_one_nonempty_target_and_acceptance_are_required(
    sections: OrderedSequence[Section],
) -> None:
    result = rendered(
        LANE,
        ticket=replace(TICKET, sections=FrozenList(sections)),
        revision="r",
    )
    assert isinstance(result, Err)


def test_a_different_issue_and_missing_revision_are_refused() -> None:
    assert isinstance(
        rendered(
            replace(LANE, issue=IssueId("1452")), ticket=TICKET, revision="r1"
        ),
        Err,
    )
    assert isinstance(rendered(LANE, ticket=TICKET, revision=""), Err)


def payload(
    sections: OrderedSequence[Section],
    *,
    revision: str = "r1",
) -> bytes:
    entries = FrozenList(
        FrozenOrderedDict.of({"heading": item.heading, "text": item.text})
        for item in sections
    )
    issue = FrozenOrderedDict[str, json.Value]((
        ("id", "1451"),
        ("title", "Load the room once"),
        ("sections", entries),
    ))
    valid = FrozenOrderedDict.of({"issue": issue})
    state = FrozenOrderedDict.of({"Valid": valid})
    record = FrozenOrderedDict[str, json.Value]((
        ("revision", revision),
        ("state", state),
    ))
    return ok(json.encode(FrozenOrderedDict.of({"record": record}))).encode()


def test_refuse_before_any_write_when_home_reports_no_target(
    tmp_path: Path,
) -> None:
    def read(call: Invocation) -> Finished:
        assert call.argv == ("home", "issue", "show", "demo", "1451", "--json")
        return Finished(status=0, stdout=payload(FrozenList((DONE,))))

    found = prepare(shell(tmp_path, tools=faked(read)), assignment=LANE)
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

    assert isinstance(
        prepare(shell(tmp_path, tools=faked(read)), assignment=LANE), Err
    )


def captured(call: Invocation) -> str:
    assert call.argv == (
        "home",
        "canvas",
        "put",
        "demo",
        "1451",
        "brief-integrator",
    )
    assert isinstance(call.streams, SeparateStreams)
    assert call.streams.stdin is not None
    canvas = ok(as_type[json.Text[Canvas]](call.streams.stdin.decode()))
    (block,) = canvas.blocks
    return f"# {canvas.title}\n\n{block.prose.text}\n"


def test_a_different_file_prevents_publication(tmp_path: Path) -> None:
    def not_reached(_: Invocation) -> Finished:
        pytest.fail("the issue must stay untouched")

    destination = tmp_path / "brief.md"
    _ = destination.write_bytes(b"another brief")
    prepared = ok(rendered(LANE, ticket=TICKET, revision="r1"))
    result = deliver(
        shell(tmp_path, tools=faked(not_reached)),
        brief=prepared,
        output=destination,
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
    result = deliver(
        shell(tmp_path, tools=faked(not_reached)),
        brief=prepared,
        output=destination,
    )
    assert isinstance(result, Err)
    assert destination.is_symlink()


def tracker(destination: Path, *, recorded: Finished) -> Faked:
    def invoke(call: Invocation) -> Finished:
        match call.argv:
            case ("home", "issue", "show", "demo", "1451", "--json"):
                return Finished(status=0, stdout=payload(TICKET.sections))
            case _:
                assert captured(call) == destination.read_text(encoding="utf-8")
                return recorded

    return invoke


def test_brief_retries_only_the_requested_revision(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def changed(call: Invocation) -> Finished:
        assert call.argv == ("home", "issue", "show", "demo", "1451", "--json")
        return Finished(
            status=0, stdout=payload(TICKET.sections, revision="r2")
        )

    arguments = ("brief", "demo", "1451", "integrator", "lane.md")
    wanted = ok(rendered(LANE, ticket=TICKET, revision="r1")).markdown
    destination = tmp_path / "lane.md"
    refused = tracker(
        destination, recorded=Finished(status=1, stderr=b"confirmation lost")
    )
    retried = tracker(destination, recorded=Finished(status=0))
    assert (
        commanded(shell(tmp_path, tools=faked(refused)), given=arguments) == 2
    )
    assert "confirmation lost" in capsys.readouterr().err
    assert destination.read_bytes() == wanted.encode()
    assert (
        commanded(shell(tmp_path, tools=faked(changed)), given=arguments) == 2
    )
    assert "different contents" in capsys.readouterr().err
    assert destination.read_bytes() == wanted.encode()
    assert (
        commanded(shell(tmp_path, tools=faked(retried)), given=arguments) == 0
    )
    assert destination.read_bytes() == wanted.encode()


def test_home_read_failure_stops_before_the_brief_is_written(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unavailable(call: Invocation) -> Finished:
        assert call.argv == ("home", "issue", "show", "demo", "1451", "--json")
        return Finished(status=1, stderr=b"tracker unavailable")

    arguments = ("brief", "demo", "1451", "worker", "lane.md")
    assert (
        commanded(shell(tmp_path, tools=faked(unavailable)), given=arguments)
        == 2
    )
    assert "tracker unavailable" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())
