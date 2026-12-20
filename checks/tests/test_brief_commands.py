from pathlib import Path

import pytest
from standards_testkit.helpers import ok
from standards_testkit.shells import faked, shell
from std.codec import Json
lazy from standards_testkit.shells import Faked

from checks.cli import commanded
from checks.plan.briefs import Canvas, rendered
from checks.plan.declaration import Finished, SeparateStreams
from tests.brief_data import LANE, TICKET, payload
lazy from checks.plan.declaration import Invocation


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
    text = call.streams.stdin.decode()
    canvas = ok(Json(Canvas).parse(text))
    (block,) = canvas.blocks
    return f"# {canvas.title}\n\n{block.prose.text}\n"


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
    refusing = shell(tmp_path, tools=faked(refused))
    assert commanded(refusing, given=arguments) == 2
    assert "confirmation lost" in capsys.readouterr().err
    assert destination.read_bytes() == wanted.encode()
    outdated = shell(tmp_path, tools=faked(changed))
    assert commanded(outdated, given=arguments) == 2
    assert "different contents" in capsys.readouterr().err
    assert destination.read_bytes() == wanted.encode()
    retrying = shell(tmp_path, tools=faked(retried))
    assert commanded(retrying, given=arguments) == 0
    assert destination.read_bytes() == wanted.encode()


def test_home_read_failure_stops_before_the_brief_is_written(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unavailable(call: Invocation) -> Finished:
        assert call.argv == ("home", "issue", "show", "demo", "1451", "--json")
        return Finished(status=1, stderr=b"tracker unavailable")

    arguments = ("brief", "demo", "1451", "worker", "lane.md")
    offline = shell(tmp_path, tools=faked(unavailable))
    assert commanded(offline, given=arguments) == 2
    assert "tracker unavailable" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())
