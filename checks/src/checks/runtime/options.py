from enum import Enum
from pathlib import Path
from typing import Literal, final

from std.collections import FrozenList
from std.program import Flag, Option, Positional, about
from std.record import record
from std.schema import Whole

from checks.plan.briefs import Role
from checks.plan.selection import RunScope


@final
class Seconds(Whole, least=1): ...


@final
class ProofUse(Enum):
    PUBLISH = "publish"
    REUSE = "reuse"


@final
@about("run checks without a pass, record the passes and push them")
@record
class Run:
    run_scope: Flag[RunScope] = Flag(
        on="static",
        default="full",
        spelling="--static",
        text="run the fast checks only, skipping tests and project commands",
    )
    parts: Positional[FrozenList[str]] = Positional(
        default=FrozenList[str](),
        metavar="PART",
        text="the parts to run, all if none",
    )


@final
@about("verify the evidence for each check")
@record
class Verify:
    proof: Option[ProofUse | None] = Option(
        default=None,
        metavar="publish|reuse",
        text=(
            "publish a complete ordinary verification for the open pull"
            " request, or reuse a complete pass for an identical merge-group"
            " tree and run the missing units in the queue"
        ),
    )


@final
@about("emit the complete verification keys at a clean checkout's commit")
@record
class OutcomePlan:
    commit: Positional[str] = Positional(text="the full object ID of HEAD")
    verification_keys: Option[Path | None] = Option(
        default=None,
        metavar="FILE",
        text="also write the keys checked by verify without aggregate mutation keys",
    )


@final
@about("measure mutation survivors")
@record
class Mutate:
    parts: Positional[FrozenList[str]] = Positional(
        default=FrozenList[str](),
        metavar="PART",
        text="the parts to measure, all if none",
    )


@final
@about("refresh generated sections in project documentation")
@record
class Generate:
    name: Positional[Literal["architecture"]] = Positional()


@final
@about("draw fresh property examples for selected core tests")
@record
class Explore:
    part: Positional[str] = Positional(metavar="PART")
    targets: Positional[FrozenList[str]] = Positional(
        metavar="TEST",
        text="pytest node IDs, Cargo test name filters, or Vitest file filters",
    )
    seconds: Option[Seconds | None] = Option(
        default=None, text="stop exploration after this many seconds"
    )


@final
@about("write the fixes the checks declare and name each file changed")
@record
class Fix:
    parts: Positional[FrozenList[str]] = Positional(
        default=FrozenList[str](),
        metavar="PART",
        text="the parts to fix, all if none",
    )


@final
@about(
    "write agent skills into .agents/skills and name each rule without a note or topic"
)
@record
class Skills:
    pass


@final
@about("write a lane brief and record it on the issue")
@record
class Brief:
    project: Positional[str] = Positional()
    issue: Positional[str] = Positional()
    role: Positional[Role] = Positional(text="integrator or worker")
    output: Positional[Path] = Positional(
        metavar="FILE", text="write a new brief or retry an identical one"
    )


type Command = (
    Run
    | Verify
    | OutcomePlan
    | Mutate
    | Generate
    | Explore
    | Fix
    | Skills
    | Brief
)
