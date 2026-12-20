from typing import Final

from standards_testkit.helpers import ok
from std.codec import Json, JsonValue
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from checks.plan.briefs import Assignment, IssueId, Section, Ticket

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


def payload(
    sections: OrderedSequence[Section],
    *,
    revision: str = "r1",
) -> bytes:
    entries = FrozenList(
        FrozenOrderedDict.of({"heading": item.heading, "text": item.text})
        for item in sections
    )
    issue = FrozenOrderedDict[str, JsonValue]((
        ("id", "1451"),
        ("title", "Load the room once"),
        ("sections", entries),
    ))
    valid = FrozenOrderedDict.of({"issue": issue})
    state = FrozenOrderedDict.of({"Valid": valid})
    record = FrozenOrderedDict[str, JsonValue]((
        ("revision", revision),
        ("state", state),
    ))
    document = FrozenOrderedDict.of({"record": record})
    return ok(Json.render(document)).encode()
