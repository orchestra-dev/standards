from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import indexed
from standards_python.rules.failure_overlap import candidates

IMPORTED: Final = """\
from std.effect import effect as in_effect
from std.result import failing as in_result
from typing import Optional as Maybe, Union as Choice
from types_for_test import Failure as Kind, Parent as Value

@in_result(Kind)
def first() -> "Maybe[Choice[Value, Kind]]": ...

@in_effect(failing=Kind)
async def second() -> "object | Kind": ...
"""

UNRELATED: Final = """\
from std.effect import effect

def failing(kind: type): ...

@failing(ValueError)
def local_decorator() -> object: ...

@effect
async def no_failure_kind() -> object: ...
"""


def test_the_rule_reads_aliased_decorators_and_quoted_union_members() -> None:
    index = partial(indexed, root=Path.cwd())
    found = candidates(
        FrozenOrderedDict.of({PurePosixPath("app.py"): IMPORTED}),
        index=index,
    )
    assert FrozenList.of(
        (row.decorator, row.failure, row.member) for row in found
    ) == (
        ("@failing", "Kind", "Value"),
        ("@effect", "Kind", "object"),
    )


def test_the_rule_only_probes_the_std_decorators_that_split_failures() -> None:
    index = partial(indexed, root=Path.cwd())
    found = candidates(
        FrozenOrderedDict.of({PurePosixPath("app.py"): UNRELATED}),
        index=index,
    )
    assert next(found, None) is None
