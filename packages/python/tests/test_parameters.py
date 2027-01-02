from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.values import Failed, Passed
from checks.runtime.adapters import completed
from checks.runtime.fixing import fixed
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.result import raised

from standards_python.languages.python import checks
from standards_python.rules.parameters import commas, corrected

BEFORE: Final = """def drawn_edges(
    symbols: OrderedSequence[Symbol], *, edges: OrderedSequence[Edge]
) -> OrderedSet[Edge]: ...
"""
AFTER: Final = """def drawn_edges(
    symbols: OrderedSequence[Symbol],
    *,
    edges: OrderedSequence[Edge],
) -> OrderedSet[Edge]: ...
"""


@pytest.mark.parametrize(
    "parameter",
    FrozenList(
        "a: T, /",
        "a: T, /, *, fallback: T",
        "*args: T",
        "**kwargs: T",
        "name: str = 'å'",
        "value: T = source(1, (2, 3))",
        "value: T = (1, 2, 3,)",
    ),
)
def test_the_comma_belongs_before_the_comment(parameter: str) -> None:
    header = (
        "class Group:\r\n    async def pick[T: tuple[int, str]](\r\n        "
    )
    tail = "  # last parameter\r\n    ) -> T: ...\r\n"
    original = f"{header}{parameter}{tail}".encode()
    expected = f"{header}{parameter},{tail}".encode()
    assert corrected(original) == expected
    assert corrected(expected) == expected


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "def f(a, b): ...",
        "def f(\n): ...",
        "def f(  # empty\n): ...",
        "def f(x) -> tuple[\n    int, str\n]: ...",
        "@decorate(\n    limit=5\n)\ndef f(x): ...",
        "def f(x,\n      y,  # kept\n): ...",
        "value = function(\n    x\n)",
        "def f(x: str = ')'): ...",
        "def f(\n    x: int =\n): ...",
    ),
)
def test_other_multiline_constructs_stay_as_written(source: str) -> None:
    assert corrected(source.encode()) == source.encode()


def test_the_check_reports_each_header_including_local_functions() -> None:
    text = (
        b"def f(\n    x):\n    def g(\n        y): return y\n    return g(x)\n"
    )
    assert FrozenList.of(site.line for site in commas(text)) == (2, 4)
    assert corrected(text) == text.replace(b"x):", b"x,):").replace(
        b"y):", b"y,):"
    )


def test_the_pinned_formatter_expands_a_wrapped_header_once(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(root, files=FrozenOrderedDict.of({"subject.py": BEFORE}))
    tracked(root)
    given = shells.real(root, tools=SUBPROCESSES)
    [check] = (
        step for step in completed(checks(given)) if step.name == "format"
    )
    verdict = shells.checked("python", check="format", given=given)
    assert isinstance(verdict.status, Failed)
    [finding] = verdict.findings
    assert (finding.path, finding.line, finding.rule) == (
        PurePosixPath("subject.py"),
        2,
        "multiline-parameter-comma",
    )
    assert (root / "subject.py").read_bytes() == BEFORE.encode()
    assert isinstance(
        raised(fixed(check, context=given) > runtime.run).verdict.status, Passed
    )
    assert (root / "subject.py").read_bytes() == AFTER.encode()
    assert isinstance(
        shells.checked("python", check="format", given=given).status, Passed
    )
    assert isinstance(
        raised(fixed(check, context=given) > runtime.run).verdict.status, Passed
    )
    assert (root / "subject.py").read_bytes() == AFTER.encode()


def test_the_format_check_names_every_file_it_would_change(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "comma.py": BEFORE,
            "fine.py": AFTER,
            "spaces.py": "x=1\n",
            "syntax.py": "x = (\n",
        }),
    )
    tracked(root)
    verdict = shells.checked(
        "python", check="format", given=shells.real(root, tools=SUBPROCESSES)
    )
    assert FrozenList.of(
        (str(finding.path), finding.rule) for finding in verdict.findings
    ) == (
        ("comma.py", "multiline-parameter-comma"),
        ("spaces.py", "unformatted"),
        ("syntax.py", "invalid-syntax"),
    )


def test_the_formatter_wraps_an_overlong_single_line_and_finishes_in_one_fix(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    original = BEFORE.replace("(\n    ", "(").replace("\n)", ")")
    write(root, files=FrozenOrderedDict.of({"subject.py": original}))
    tracked(root)
    given = shells.real(root, tools=SUBPROCESSES)
    [check] = (
        step for step in completed(checks(given)) if step.name == "format"
    )
    assert isinstance(
        raised(fixed(check, context=given) > runtime.run).verdict.status, Passed
    )
    assert (root / "subject.py").read_bytes() == AFTER.encode()
    assert not raised(fixed(check, context=given) > runtime.run).changed
