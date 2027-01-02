from typing import Final, Literal, NewType, final

from std.collections import FrozenList
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

IssueId = NewType("IssueId", str)
type Role = Literal["integrator", "worker"]

TEMPLATE: Final = "2"
REQUIRED: Final = FrozenList("Deletion target", "Acceptance")
STANDING: Final = """Run narrow checks for the units you change and their affected callers. Keep the checkout and its Librarian evidence together.

Report regressions with the affected unit, inputs and elapsed time.

Stop at push. Report the branch, commit, checks and any unresolved failures. The coordinator handles the merge queue and CI."""


@final
@record
class Assignment:
    project: str
    issue: IssueId
    role: Role


@final
@record
class Section:
    heading: str
    text: str


@final
@record(unknown="ignore")
class Ticket:
    id: IssueId
    title: str
    sections: FrozenList[Section]


@final
@record
class Prose:
    text: str


@final
@record
class Block:
    prose: Prose


@final
@record
class Canvas:
    title: str
    blocks: FrozenList[Block]


@final
@record
class Brief:
    assignment: Assignment
    title: str
    text: str

    @property
    def name(self) -> str:
        return f"brief-{self.assignment.role}"

    @property
    def markdown(self) -> str:
        return f"# {self.title}\n\n{self.text}\n"


def required(ticket: Ticket, *, name: str) -> bool:
    match FrozenList.of(
        section.text
        for section in ticket.sections
        if section.heading.strip().casefold() == name.casefold()
    ):
        case [text] if text.strip():
            return True
        case _:
            return False


def scope(role: Role) -> str:
    return (
        "Integrate the assigned changes and verify their shared boundaries. Leave the full run to the merge queue when it verifies this revision. For local proof, use `checks verify` first. Run `checks run` once for missing evidence and verify in the same checkout. Report what you removed."
        if role == "integrator"
        else "Change only the assigned units. Report the checks you ran and what you removed against the target."
    )


def rendered(
    assignment: Assignment,
    *,
    ticket: Ticket,
    revision: str,
) -> Result[Brief, Malformed]:
    if ticket.id != assignment.issue or not revision.strip():
        return Err(
            Malformed(
                message="Home must supply the requested issue and its revision"
            )
        )
    if missing := FrozenList.of(
        name for name in REQUIRED if not required(ticket, name=name)
    ):
        return Err(
            Malformed(
                message=f"Expected one nonempty section for each of {', '.join(missing)}"
            )
        )
    text = "\n\n".join((
        f"Issue revision `{revision}` · Brief template {TEMPLATE}",
        f"## {ticket.title}",
        *(
            f"## {section.heading}\n\n{section.text}"
            for section in ticket.sections
        ),
        "## Lane instructions",
        scope(assignment.role),
        STANDING,
    ))
    return Ok(
        Brief(
            assignment=assignment,
            title=f"{assignment.project} #{ticket.id} · {assignment.role}",
            text=text,
        )
    )
