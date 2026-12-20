from functools import partial
from pathlib import Path
from typing import final
lazy from collections.abc import Iterable

from std.codec import as_type, as_value, decode_text, json
from std.collections import FrozenList
from std.effect import effect, threaded
from std.files import read_bytes, write_bytes
from std.record import record
from std.result import Err, Ok, Result, Steps, do, value
from std.runtime import run
from std.schema import Malformed, keyed, pascal

from checks.plan.briefs import Assignment, Brief, IssueId, Ticket, rendered
from checks.plan.declaration import Invocation, SeparateStreams
lazy from checks.runtime import options
lazy from checks.runtime.shell import Shell


@final
@record(unknown="ignore")
class Accepted:
    issue: Ticket


@final
@keyed(pascal)
@record
class State:
    valid: Accepted


@final
@record(unknown="ignore")
class IssueRecord:
    revision: str
    state: State


@final
@record(unknown="ignore")
class Response:
    record: IssueRecord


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


def home(
    shell: Shell,
    *,
    words: Iterable[str],
    data: bytes | None = None,
) -> Result[str, Malformed]:
    completed = shell.tools.run(
        Invocation(
            argv=FrozenList(("home", *words)),
            cwd=str(shell.folder),
            env=shell.environment,
            streams=SeparateStreams(stdin=data),
        )
    )
    if completed.status:
        detail = (
            (completed.stderr or completed.stdout)
            .decode(errors="replace")
            .strip()
        )
        return Err(
            Malformed(
                message=f"Home failed with status {completed.status}. {detail}"
            )
        )
    return decode_text(completed.stdout)


@do
def prepare(shell: Shell, *, assignment: Assignment) -> Steps[Brief, Malformed]:
    response = (
        yield from home(
            shell,
            words=(
                "issue",
                "show",
                assignment.project,
                assignment.issue,
                "--json",
            ),
        )
        >> as_type[json.Text[Response]]
    )
    received = response.record
    brief = yield from rendered(
        assignment,
        ticket=received.state.valid.issue,
        revision=received.revision,
    )
    return brief


@effect
async def placed(output: Path, *, content: bytes) -> Result[None, Malformed]:
    match await write_bytes(output, content, mode="exclusive"):
        case Ok():
            return Ok(None)
        case Err(FileExistsError()):
            regular = partial(output.is_file, follow_symlinks=False)
            if not value(await threaded(regular)):
                return Err(
                    Malformed(message=f"{output} must be a regular file")
                )
            match await read_bytes(output):
                case Ok(held) if held == content:
                    return Ok(None)
                case _:
                    return Err(
                        Malformed(
                            message=f"{output} already exists with different contents"
                        )
                    )
        case refused:
            return Err(Malformed(message=str(refused.error)))


@do
def deliver(
    shell: Shell,
    *,
    brief: Brief,
    output: Path,
) -> Steps[None, Malformed]:
    ticket = brief.assignment
    data = Canvas(
        title=brief.title,
        blocks=FrozenList((Block(prose=Prose(text=brief.text)),)),
    )
    encoded = (
        yield from as_value[json.Value](data, preserve_type=False)
        >> json.encode
    )
    yield from run(
        placed(output, content=brief.markdown.encode()), core_limit=1
    )
    _ = yield from home(
        shell,
        words=("canvas", "put", ticket.project, ticket.issue, brief.name),
        data=encoded.encode(),
    )


@do
def issued(shell: Shell, *, command: options.Brief) -> Steps[None, Malformed]:
    assignment = Assignment(
        project=command.project, issue=IssueId(command.issue), role=command.role
    )
    prepared = yield from prepare(shell, assignment=assignment)
    yield from deliver(
        shell, brief=prepared, output=shell.folder / command.output
    )


def written(shell: Shell, *, command: options.Brief) -> int:
    match issued(shell, command=command):
        case Err(problem):
            _ = shell.tell(f"checks brief: {problem.message}\n")
            return 2
        case _:
            _ = shell.write(
                f"checks brief: wrote {command.output} and recorded it on {command.project} #{command.issue}\n"
            )
            return 0
