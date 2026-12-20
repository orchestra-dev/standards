from pathlib import Path
from typing import Annotated, Literal, final

from standards_cli.arguments import build
from standards_cli.schema import Flag, Help, Positional
from std.collections import FrozenList
from std.record import record
lazy from standards_cli.arguments import Parser

from checks.plan.briefs import Role
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.selection import RunScope
from checks.runtime.exploration import BUDGET
from checks.runtime.queue_proof import ProofMode


@final
@record
class Run:
    command: Annotated[
        Literal["run"],
        Help(text="run checks without a pass, record the passes and push them"),
    ]
    run_scope: Annotated[
        RunScope,
        Flag(
            spelling="--static",
            value="static",
            text="run the fast checks only, skipping tests and project commands",
        ),
    ] = "full"
    parts: Annotated[
        FrozenList[str],
        Positional(metavar="PART", text="the parts to run, all if none"),
    ] = FrozenList[str]()


@final
@record
class Verify:
    command: Annotated[
        Literal["verify"], Help(text="verify the evidence for each check")
    ]
    proof_mode: Annotated[
        ProofMode | None,
        Flag(
            spelling="--publish-proof",
            value=ProofMode.PUBLISH,
            text="publish a complete ordinary verification for the open pull request",
        ),
        Flag(
            spelling="--reuse-proof",
            value=ProofMode.REUSE,
            text="reuse a complete pass for an identical merge-group tree or run the missing units in the queue",
        ),
    ] = None


@final
@record
class Plan:
    command: Annotated[
        Literal["outcome-plan"],
        Help(
            text="emit the complete verification keys at a clean checkout's commit"
        ),
    ]
    commit: Annotated[str, Positional(text="the full object ID of HEAD")]
    verification_keys: Annotated[
        Path | None,
        Help(
            metavar="FILE",
            text="also write the keys checked by verify without aggregate mutation keys",
        ),
    ] = None


@final
@record
class Mutate:
    command: Annotated[
        Literal["mutate"], Help(text="measure mutation survivors")
    ]
    parts: Annotated[
        FrozenList[str],
        Positional(metavar="PART", text="the parts to measure, all if none"),
    ] = FrozenList[str]()


@final
@record
class Generate:
    command: Annotated[
        Literal["generate"],
        Help(text="refresh generated sections in project documentation"),
    ]
    name: Annotated[Literal["architecture"], Positional()]


@final
@record
class Explore:
    command: Annotated[
        Literal["explore"],
        Help(text="draw fresh property examples for selected core tests"),
    ]
    seconds: Annotated[
        int, Help(text=f"wall-clock budget in seconds (default {BUDGET})")
    ] = BUDGET
    part: Annotated[str, Positional(metavar="PART")]
    targets: Annotated[
        FrozenList[str],
        Positional(
            metavar="TEST",
            text="pytest node IDs, Cargo test name filters, or Vitest file filters",
        ),
    ]


@final
@record
class Fix:
    command: Annotated[
        Literal["fix"],
        Help(
            text="write the fixes the checks declare and name each file changed"
        ),
    ]
    parts: Annotated[
        FrozenList[str],
        Positional(metavar="PART", text="the parts to fix, all if none"),
    ] = FrozenList[str]()


@final
@record
class Skills:
    command: Annotated[
        Literal["skills"],
        Help(
            text="write agent skills into .agents/skills and name each rule without a note or topic"
        ),
    ]


@final
@record
class Brief:
    command: Annotated[
        Literal["brief"],
        Help(text="write a lane brief and record it on the issue"),
    ]
    project: Annotated[str, Positional(metavar="PROJECT")]
    issue: Annotated[str, Positional(metavar="ISSUE")]
    role: Annotated[Role, Positional()]
    output: Annotated[
        Path,
        Positional(
            metavar="FILE", text="write a new brief or retry an identical one"
        ),
    ]


type Command = (
    Run | Verify | Plan | Mutate | Generate | Explore | Fix | Skills | Brief
)


def parser() -> Parser[Command]:
    return build(
        Command,
        program="checks",
        description=f"Run, verify or fix the checks of the parts in {CHECKS_TOML}.",
    )
