from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from standards_python.rules.banned import RuleScope, run
lazy from standards_python.rules.pyproject import ProjectRole

PATH: Final = PurePosixPath("src/engine/continuations.py")
REBOUND: Final = "name-each-value"
CARRIED: Final = "fold-the-accumulator"
BOTH: Final = FrozenList(REBOUND, CARRIED)
NAME: Final = FrozenList(REBOUND)
PENDING: Final = """\
async def apply(ended):
    pending: Pending | None = started(ended)
    while (pending := await pending) is not None:
        ...
    return ended.result()
"""
EARLIER: Final = """\
def started(ended):
    walked = Last(ended)
    while not isinstance(walked := walked.earlier(), Begun):
        ...
    return walked.first
"""
STREAM: Final = """\
async def consume(self, items):
    held = self.initial()
    async for item in items:
        match item:
            case Err(error):
                return Err(error)
            case _:
                held = self.step(held, item.value)
    return Ok(held)
"""
STEPS: Final = """\
async def fold(first, follows):
    result = await first()
    for follow in follows:
        result = await follow(result)
    return result
"""


def judged(
    source: str,
    *,
    statement: str,
    candidates: OrderedSequence[str],
    role: ProjectRole | None,
) -> Iterator[str]:
    line, column = next(
        (number, text.index(statement))
        for number, text in enumerate(source.splitlines(), start=1)
        if statement in text
    )
    outcome = run(
        FrozenList.of(
            Match(
                path=PATH,
                line=line,
                column=column,
                rule=rule,
                message=rule,
                item=UNNAMED,
            )
            for rule in candidates
        ),
        sources=FrozenOrderedDict.of({PATH: source}),
        exceptions=load(None),
        standard=(),
        scope=RuleScope(role=role),
    )
    return (str(finding.rule) for finding in outcome.findings)


@pytest.mark.parametrize(
    ("source", "statement", "candidates"),
    FrozenList(
        (PENDING, "pending :=", NAME),
        (EARLIER, "walked :=", NAME),
        (STREAM, "held = self.step", BOTH),
        (STEPS, "result = await follow", BOTH),
        (
            STEPS.replace("for follow", "async for follow"),
            "result = await follow",
            BOTH,
        ),
    ),
)
def test_only_the_runtime_can_drive_a_continuation_or_stream(
    source: str,
    statement: str,
    candidates: OrderedSequence[str],
) -> None:
    assert (
        FrozenList.of(
            judged(
                source, statement=statement, candidates=candidates, role=None
            )
        )
        == candidates
    )
    assert not FrozenList.of(
        judged(
            source, statement=statement, candidates=candidates, role="runtime"
        )
    )


@pytest.mark.parametrize(
    ("source", "statement"),
    FrozenList(
        (
            EARLIER.replace("started(ended)", "started(ended, isinstance)"),
            "walked :=",
        ),
        (
            STREAM.replace("match item:", "match (held := current()):"),
            "held = self.step",
        ),
        (
            STREAM.replace("in items:", "in (held := items):"),
            "held = self.step",
        ),
        (
            STREAM.replace("match item:", "match other:"),
            "held = self.step",
        ),
        (PENDING.replace("await pending", "await other"), "pending :="),
        (PENDING.replace("...", "publish(pending)"), "pending :="),
        (PENDING.replace("pending :=", "other :="), "other :="),
        (EARLIER.replace("walked.earlier()", "other.earlier()"), "walked :="),
        (EARLIER.replace("earlier()", "earlier(other)"), "walked :="),
        (
            STEPS.replace("follow(result)", "follow(other)"),
            "result = await follow",
        ),
        (STEPS.replace("await follow", "follow"), "result = follow"),
        (
            STEPS.replace("await follow", "await unrelated"),
            "result = await unrelated",
        ),
        (
            STEPS.replace(
                "        result =", "        if ready:\n            result ="
            ),
            "result = await follow",
        ),
        (
            STEPS.replace(
                "    return result", "        result = other\n    return result"
            ),
            "result = await follow",
        ),
        (
            STREAM.replace("held, item.value", "held, other.value"),
            "held = self.step",
        ),
        (STREAM.replace("async for", "for"), "held = self.step"),
        (
            STREAM.replace("return Err(error)", "continue"),
            "held = self.step",
        ),
        (
            STREAM.replace("held, item.value", "other, item.value"),
            "held = self.step",
        ),
    ),
)
def test_the_runtime_keeps_unrelated_rebinding(
    source: str,
    statement: str,
) -> None:
    assert (
        FrozenList.of(
            judged(source, statement=statement, candidates=BOTH, role="runtime")
        )
        == BOTH
    )


def test_a_fold_permission_applies_to_only_its_own_site_and_rules() -> None:
    found = judged(
        PENDING,
        statement="pending :=",
        candidates=FrozenList(REBOUND, "another-rule"),
        role="runtime",
    )
    assert FrozenList.of(found) == ("another-rule",)
    assert (
        FrozenList.of(
            judged(
                PENDING + PENDING.replace("await pending", "await other"),
                statement="pending := await other",
                candidates=NAME,
                role="runtime",
            )
        )
        == NAME
    )
