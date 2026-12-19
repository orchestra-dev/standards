import re
from dataclasses import field
from enum import Enum, auto
from itertools import takewhile
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedSequence, OrderedSet

from checks.base.schema import Schema

RULE: Final = "workflows/run"
COMPOSITE: Final = "composite"
SHELL: Final = "bash"
EXPRESSION: Final = "${{"
REDIRECTS: Final = FrozenOrderedSet((">", ">>"))
OPERATOR: Final = re.compile(r"[();<>|&]+")
SINGLE: Final = r"'[^']*'"
DOUBLE: Final = r'"(?:\\.|[^"\\])*"'
WORD: Final = rf"""(?:{SINGLE}|{DOUBLE}|\\.|[^\s();<>|&'"\\])+"""
TOKEN: Final = re.compile(rf"""[();<>|&]+|{WORD}|['"]""")
QUOTES: Final = FrozenOrderedSet(("'", '"'))
KEYWORDS: Final = FrozenOrderedSet((
    "if",
    "for",
    "while",
    "until",
    "case",
    "select",
    "function",
    "{",
    "[[",
    "eval",
    "source",
    ".",
))
ASSIGNMENT: Final = re.compile(r"[A-Za-z_]\w*\+?=")
SUBSTITUTION: Final = re.compile(r"`|\$\(")
OPERATED: Final = re.compile(r"\$\{(?!\{|\w+\})")
SHELLS: Final = "bash|sh|zsh|dash|ksh|pwsh"
INTERPRETER: Final = re.compile(
    rf"(?:python|pypy|node|deno|bun|perl|ruby|php|{SHELLS})[\d.]*",
)
CODE_FLAGS: Final = FrozenOrderedSet(("-c", "-e", "-p", "--eval", "--print"))
FIX: Final = (
    "fix: run one command a line with plain arguments, and move any logic"
    " into a Python script or command of the project that the step runs"
)


@final
@record
class WorkflowStep:
    run: str | None = None
    shell: str | None = None


class LiteralCondition(Enum):
    ENABLED = auto()
    DISABLED = auto()


@final
@record
class WorkflowJob:
    name: str | None = None
    condition: str | LiteralCondition | None = None
    shell: str | None = None
    steps: FrozenList[WorkflowStep] = field(default_factory=FrozenList)


@final
@record
class Workflow:
    events: FrozenList[str] = field(default_factory=FrozenList)
    shell: str | None = None
    using: str | None = None
    steps: FrozenList[WorkflowStep] = field(default_factory=FrozenList)
    jobs: FrozenOrderedDict[str, WorkflowJob] = field(
        default_factory=FrozenOrderedDict,
    )


STEP_FILE: Final[Schema[Workflow]] = Schema(name="StepFile")


@final
@record
class Located:
    place: str
    run: str | None
    shell: str | None


def steps_of(
    place: str,
    *,
    steps: Iterable[WorkflowStep],
) -> Iterator[Located]:
    return (
        Located(place=f"{place}step {number}", run=step.run, shell=step.shell)
        for number, step in enumerate(steps, 1)
    )


def job_steps(name: str, *, job: WorkflowJob) -> FrozenList[Located]:
    return FrozenList((
        Located(
            place=f"the defaults of job `{name}`",
            run=None,
            shell=job.shell,
        ),
        *steps_of(f"job `{name}` ", steps=job.steps),
    ))


def located(file: Workflow) -> FrozenList[Located]:
    steps = file.steps if file.using == COMPOSITE else ()
    return FrozenList((
        Located(place="the defaults", run=None, shell=file.shell),
        *steps_of("", steps=steps),
        *(
            found
            for name, job in file.jobs.items()
            for found in job_steps(name, job=job)
        ),
    ))


def words(line: str) -> FrozenList[str]:
    found = (match.group() for match in TOKEN.finditer(line))

    def uncommented(token: str) -> bool:
        return not token.startswith("#")

    return FrozenList(takewhile(uncommented, found))


def operators(tokens: Iterable[str]) -> Iterator[str]:
    return (
        f"`{token}`"
        for token in tokens
        if OPERATOR.fullmatch(token) and token not in REDIRECTS
    )


def openings(tokens: OrderedSequence[str]) -> FrozenList[str]:
    if not tokens:
        return FrozenList()
    first = next(iter(tokens))
    if first in KEYWORDS:
        return FrozenList((f"`{first}`",))
    if ASSIGNMENT.match(first):
        return FrozenList(("a variable assignment",))
    return FrozenList()


def expansions(tokens: Iterable[str]) -> Iterator[str]:
    double = FrozenList(token for token in tokens if not token.startswith("'"))
    return (
        name
        for name, found in (
            (
                "a command substitution",
                any(SUBSTITUTION.search(token) for token in double),
            ),
            (
                "a `${…}` expansion with an operator",
                any(OPERATED.search(token) for token in double),
            ),
        )
        if found
    )


def inline_code(tokens: OrderedSequence[str]) -> FrozenList[str]:
    names = FrozenList(PurePosixPath(token).name for token in tokens)
    return FrozenList(
        f"inline `{name} {flag}` code"
        for position, name in enumerate(names)
        if INTERPRETER.fullmatch(name)
        for flag in tokens[position + 1 :]
        if flag in CODE_FLAGS
    )[:1]


def line_faults(line: str) -> FrozenList[str]:
    tokens = words(line)
    if QUOTES & FrozenOrderedSet(tokens):
        return FrozenList(("an unclosed quote",))
    return FrozenList((
        *openings(tokens),
        *operators(tokens),
        *expansions(tokens),
        *inline_code(tokens),
    ))


def script_faults(script: str) -> FrozenList[str]:
    expression = ("a `${{ }}` expression",) if EXPRESSION in script else ()
    joined = script.replace("\\\n", "")
    return FrozenList((
        *expression,
        *(fault for line in joined.splitlines() for fault in line_faults(line)),
    ))


def faults(step: Located) -> OrderedSet[str]:
    shell = step.shell
    wrong = (f"`shell: {shell}`",) if shell not in {None, SHELL} else ()
    found = script_faults(step.run) if step.run else ()
    return FrozenOrderedSet((*wrong, *found))


def reported(
    path: PurePosixPath,
    *,
    step: Located,
    found: Iterable[str],
) -> str:
    return (
        f"{path}: {step.place} uses {', '.join(found)} [{RULE}]; {FIX}, or,"
        f" if it can't apply, a `{RULE}` exception with its reason"
    )


def findings(path: PurePosixPath, *, file: Workflow) -> Iterator[str]:
    return (
        reported(path, step=step, found=found)
        for step in located(file)
        if (found := faults(step))
    )
