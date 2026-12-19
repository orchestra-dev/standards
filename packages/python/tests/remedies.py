from typing import Final, final

from checks.base.exceptions import RuleId
from std.collections import FrozenList
from std.record import record

PROJECT: Final = """\
[project]
name = "remedies"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = ["std"]

[tool.standards]
pure = ["std.collections", "std.record"]
interfaces = [
    "remedies.checked_position",
    "remedies.closed_typeddict",
    "remedies.declarations_are_final",
    "remedies.immutable_constructors",
    "remedies.immutable_literals",
    "remedies.lazy_import",
    "remedies.rewrap_the_domain_type",
    "remedies.variadic_tuple",
    "remedies.specialise_the_call",
    "remedies.get_then_none_check",
]

[[tool.importlinter.contracts]]
name = "the shell is above the core"
type = "layers"
containers = ["remedies"]
layers = [
    "closed_typeddict | specialise_the_call",
    "checked_position | declarations_are_final | get_then_none_check | immutable_constructors | immutable_literals | lazy_import | rewrap_the_domain_type | variadic_tuple",
]
exhaustive = true

[tool.pytest]
addopts = ["--hypothesis-profile=fast", "-m", "not slow"]

[tool.mutmut]
pytest_add_cli_args = ["--hypothesis-profile=mutation"]
"""
CHECKS: Final = '[[part]]\nlanguage = "python"\npath = "."\n'
CHECKED_POSITION: Final = """\
from typing import final

from std.collections import FrozenList
from std.record import record
from std.result import Err, Ok, Result


@final
@record
class Capture:
    samples: FrozenList[int]


@final
@record
class InvalidPosition:
    position: int


def sample_at(
    capture: Capture,
    *,
    position: int,
) -> Result[int, InvalidPosition]:
    samples: FrozenList[int] = capture.samples
    if position < 0 or position >= len(samples):
        return Err(InvalidPosition(position=position))
    sample = samples[position]
    return Ok(sample)
"""
GET_THEN_NONE: Final = "get-then-none-check"
QUEUE_BEFORE: Final = "held: Queue[Result[A, E]] = Queue(maxsize=1)"
QUEUE_AFTER: Final = "held = Queue[Result[A, E]](maxsize=1)"
QUEUE: Final = f"""\
from asyncio import Queue

from std.result import Result


def channel[A, E](first: Result[A, E]) -> Queue[Result[A, E]]:
    {QUEUE_BEFORE}
    held.put_nowait(first)
    return held
"""


def rule_path(rule: str) -> str:
    return f"src/remedies/{rule.replace('-', '_')}.py"


@final
@record
class Rewrite:
    rule: RuleId
    source: str
    before: str
    after: str

    @property
    def path(self) -> str:
        return rule_path(self.rule)

    @property
    def expected(self) -> str:
        return self.source.replace(self.before, self.after)


REWRITES: Final = FrozenList((
    Rewrite(
        rule=RuleId("declarations-are-final"),
        source="from typing import Final\n\nLIMIT = 3\n",
        before="LIMIT =",
        after="LIMIT: Final =",
    ),
    Rewrite(
        rule=RuleId("immutable-constructors"),
        source="""\
from std.collections import FrozenList, OrderedSequence


def snapshot(rows: OrderedSequence[int]) -> OrderedSequence[int]:
    return list(reversed(rows))
""",
        before="return list(",
        after="return FrozenList(",
    ),
    Rewrite(
        rule=RuleId("immutable-literals"),
        source="""\
from std.collections import FrozenList, OrderedSequence


def defaults() -> OrderedSequence[int]:
    return [1]
""",
        before="[1]",
        after="FrozenList((1,))",
    ),
    Rewrite(
        rule=RuleId("rewrap-the-domain-type"),
        source="""\
from decimal import Decimal
from typing import NewType

Money = NewType("Money", Decimal)


def doubled(total: Money) -> Decimal:
    return total * 2
""",
        before="return total * 2",
        after="return Money(total * 2)",
    ),
    Rewrite(
        rule=RuleId("variadic-tuple"),
        source="""\
from std.collections import FrozenList, OrderedSequence


def selected(rows: OrderedSequence[int]) -> OrderedSequence[int]:
    return tuple(row for row in rows if row > 0)
""",
        before="tuple(",
        after="FrozenList(",
    ),
))
