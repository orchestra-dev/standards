from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages.ruff_policy import (
    ApiPolicy,
    Probe,
    policy_findings,
)
from standards_python.rules.banned import RuleScope, run
from standards_python.rules.tool_output import RuffViolation
lazy from standards_python.rules.pyproject import ProjectRole

MODULE: Final = PurePosixPath("src/app/implementation.py")
HOOK: Final = """\
def build(item, source, handler, /):
    return handler(source)

class Schema:
    __get_pydantic_core_schema__ = build
"""
COLLECTION: Final = """\
from abc import ABCMeta

class Values(metaclass=ABCMeta):
    __slots__ = ()
"""
CONFIGURE: Final = """\
def configure(cls: type, options):
    setattr(cls, "__pydantic_config__", options)
"""


def position(source: str, *, fragment: str) -> tuple[int, int]:
    return next(
        (row, line.index(fragment))
        for row, line in enumerate(source.splitlines(), start=1)
        if fragment in line
    )


def reported(
    source: str,
    *,
    fragment: str,
    rule: str,
    role: ProjectRole | None,
) -> Iterator[str]:
    line, column = position(source, fragment=fragment)
    result = run(
        FrozenList((
            Match(
                path=MODULE,
                line=line,
                column=column,
                rule=rule,
                message=rule,
                item=UNNAMED,
            ),
        )),
        sources=FrozenOrderedDict.of({MODULE: source}),
        exceptions=load(None),
        standard=(),
        scope=RuleScope(role=role),
    )
    return (found.rule for found in result.findings)


@pytest.mark.parametrize(
    ("source", "fragment", "rule"),
    FrozenList((
        (HOOK, "handler,", "keyword-only-tail"),
        (
            "def rebuild(cls, args): return cls.__new__(cls, *args)",
            "cls.__new__",
            "no-reflection",
        ),
        (
            "def stored(error): return error.__dict__",
            "error.__dict__",
            "namespaces-are-declared",
        ),
        (
            "def start(group): group.create_task(work())",
            "group.create_task",
            "structured-tasks",
        ),
    )),
)
@pytest.mark.parametrize("role", FrozenList((None, "runtime")))
def test_runtime_owns_serialization_and_scheduling(
    source: str,
    fragment: str,
    rule: str,
    role: ProjectRole | None,
) -> None:
    assert FrozenList(
        reported(source, fragment=fragment, rule=rule, role=role)
    ) == (() if role else (rule,))


@pytest.mark.parametrize(
    ("source", "fragment", "rule"),
    FrozenList((
        (
            HOOK.replace("__get_pydantic_core_schema__", "load"),
            "handler,",
            "keyword-only-tail",
        ),
        (
            "def f(x): return x.__annotations__",
            "x.__annotations__",
            "no-reflection",
        ),
        ("def f(): return globals()", "globals()", "namespaces-are-declared"),
        ("def f(x): x.__class__ = Other", "x.__class__", "classes-are-named"),
        (
            "def f(x): return x.__setattr__('value', 1)",
            "x.__setattr__",
            "attributes-are-declared",
        ),
    )),
)
def test_runtime_keeps_ordinary_access_and_parameter_rules(
    source: str,
    fragment: str,
    rule: str,
) -> None:
    assert FrozenList(
        reported(source, fragment=fragment, rule=rule, role="runtime")
    ) == (rule,)


@pytest.mark.parametrize(
    ("source", "fragment", "code", "runtime_findings"),
    FrozenList((
        (COLLECTION, "metaclass", "FURB180", 0),
        (
            COLLECTION.replace("__slots__ = ()", "pass"),
            "metaclass",
            "FURB180",
            1,
        ),
        (CONFIGURE, "setattr", "B010", 0),
        (
            CONFIGURE.replace("__pydantic_config__", "title"),
            "setattr",
            "B010",
            1,
        ),
        (CONFIGURE, "setattr", "F821", 1),
    )),
)
def test_runtime_lint_keeps_other_sites(
    source: str,
    fragment: str,
    code: str,
    runtime_findings: int,
) -> None:
    row, offset = position(source, fragment=fragment)
    report = RuffViolation(
        path=MODULE,
        line=row,
        column=offset + 1,
        code=code,
        name=None,
        message="reported",
    )
    profiles = FrozenList[tuple[ProjectRole | None, int]]((
        (None, 1),
        ("runtime", runtime_findings),
    ))
    for role, count in profiles:
        for probe in Probe:
            results = policy_findings(
                FrozenList((report,)),
                policy=ApiPolicy(role=role, shell=FrozenOrderedSet()),
                root=Path(),
                sources=FrozenOrderedDict.of({MODULE: source}),
                probe=probe,
            )
            assert len(FrozenList(results)) == count
