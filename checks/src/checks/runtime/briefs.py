from functools import partial
from pathlib import Path
from typing import final
lazy from collections.abc import Iterable

import std.files
from std.codec import Json, Utf8
from std.collections import FrozenList
from std.effect import Steps, do, effect
from std.record import record
from std.result import Err, Ok, Result, value
from std.runtime import run
from std.schema import Malformed, keyed, pascal

from checks.plan.briefs import (
    Assignment,
    Block,
    Brief,
    Canvas,
    IssueId,
    Prose,
    Ticket,
    rendered,
)
from checks.plan.declaration import Invocation, SeparateStreams
from checks.runtime.adapters import offload
lazy from checks.plan.host import Shell
lazy from checks.runtime import options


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


@do
def home(
    shell: Shell,
    *,
    words: Iterable[str],
    data: bytes | None = None,
) -> Steps[str, Malformed]:
    completed = yield from shell.tools.run(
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
        yield from Err(
            Malformed(
                message=f"Home failed with status {completed.status}. {detail}"
            )
        )
    text = yield from Utf8.parse(completed.stdout)
    return text


@do
def prepare(shell: Shell, *, assignment: Assignment) -> Steps[Brief, Malformed]:
    text = yield from home(
        shell,
        words=(
            "issue",
            "show",
            assignment.project,
            assignment.issue,
            "--json",
        ),
    )
    response = yield from Json(Response).parse(text)
    received = response.record
    brief = yield from rendered(
        assignment,
        ticket=received.state.valid.issue,
        revision=received.revision,
    )
    return brief


@effect
async def placed(output: Path, *, content: bytes) -> Result[None, Malformed]:
    match await (content >> std.files.write(bytes, mode="exclusive") >> output):
        case Ok():
            return Ok(None)
        case Err(FileExistsError()):
            regular = partial(output.is_file, follow_symlinks=False)
            if not value(await offload(regular)):
                return Err(
                    Malformed(message=f"{output} must be a regular file")
                )
            match await (output >> std.files.read(bytes)):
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
    encoded = yield from Json(Canvas, preserve_type=False).render(data)
    yield from placed(output, content=brief.markdown.encode())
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
    match run(issued(shell, command=command), core_limit=1):
        case Err(problem):
            _ = shell.tell(f"checks brief: {problem.message}\n")
            return 2
        case _:
            _ = shell.write(
                f"checks brief: wrote {command.output} and recorded it on {command.project} #{command.issue}\n"
            )
            return 0
