from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry
from std.collections import FrozenList, FrozenOrderedDict

from tests.installed_api import FILE, diagnostics

RULE: Final = "one-shot-pipeline-input"
STREAM: Final = """\
def _require_reusable(source): ...
def streamed(found): ...
def stream(source): ...
def each(operation): ...
class Pipeline: ...
class PipelineWriter: ...
class _Pipe: ...
pipe = _Pipe()
step = Pipeline
"""
HEADER: Final = """\
from collections.abc import Iterator as Rows, Iterable, AsyncIterator, Collection
from typing import Generator, AsyncGenerator
from std.stream import streamed as items, step as stage, pipe as start, stream, each
from std.stream import Pipeline as Job, PipelineWriter as Writer
from std.files import write as store
from std.record import record
from std.result import Ok

@record
class Report:
    rows: tuple[str, ...]

type Lines = Rows[str]

def numbered(report: Report) -> Lines: ...
def data() -> Iterable[str]: ...

def produced():
    yield "line"

async def generated():
    yield "line"

def render(line: str) -> bytes: ...

@stage
def parse_line(line: str) -> str: ...

@stream
def from_file(report: Report) -> Rows[str]: ...

def build(report: Report, rows: Rows[str], events: AsyncIterator[str], lines: Iterable[str], records: Collection[str], task: Job[str, int], output: Writer[str, str], g: Generator[str], ag: AsyncGenerator[str]):
    fresh = numbered(report)
    as_stream = items
    writing = store(str)
    return """
PIPE: Final = "items(fresh) >> parse_line ^ FrozenList"


def reports(
    root: Path,
    expression: str = PIPE,
    *,
    header: str = HEADER,
    stream: str = STREAM,
    exceptions: str = "",
) -> Iterator[str]:
    return diagnostics(
        root,
        header + expression + "\n",
        rule=RULE,
        files=FrozenOrderedDict.of({
            "std/stream.py": stream,
            "std/files.py": "def write(kind): ...\n",
            "std/result.py": "class Ok: ...\n",
        }),
        exceptions=exceptions,
    )


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        PIPE,
        "items(numbered(report))",
        "items(rows)",
        "as_stream(rows)",
        "items(produced())",
        "items(generated())",
        "items(events)",
        "items(g)",
        "items(ag)",
        "items(line for line in report.rows)",
        "items(iter(records))",
        "items(map(render, lines))",
        "items(enumerate(report.rows))",
        "items(zip(lines, lines))",
        "rows >> start >> parse_line",
        "fresh >> parse_line",
        "fresh >> stage(render)",
        "numbered(report) >> task",
        "events >> output >> path",
        "fresh >> store(str) >> path",
        "rows >> writing >> path",
    ),
)
def test_one_construction_can_be_executed_twice(
    tmp_path: Path,
    expression: str,
) -> None:
    [message] = reports(tmp_path, expression)
    assert "one-shot" in message
    assert "step(numbered) >> each(parse_line)" in message
    assert "@stream" in message
    assert "FrozenList" in message


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        "items(report.rows)",
        "items(lines)",
        "items(data())",
        "items(records)",
        "items(tuple(rows))",
        "items(Ok(rows))",
        "items(from_file(report))",
        "report >> stage(numbered) >> each(parse_line)",
        "report >> (stage(numbered) >> each(parse_line))",
        "rows >> foreign",
        "lines >> parse_line",
        "next(rows)",
        "iter(report.rows)",
        "list(map(render, rows))",
        "items(other())",
        "rows >> vendor.write(str)",
    ),
)
def test_unproven_or_upstream_iteration_is_left_alone(
    tmp_path: Path,
    expression: str,
) -> None:
    assert not FrozenList.of(reports(tmp_path, expression))


def test_support_local_names_and_scoped_exceptions(tmp_path: Path) -> None:
    old = STREAM.replace("def _require_reusable(source): ...", "")
    shadow = HEADER.replace("    return ", "    items = custom\n    return ")
    local = HEADER.replace("    return ", "    iter = custom\n    return ")
    waiver = entry(FILE.as_posix(), rule=RULE)
    assert not FrozenList.of(reports(tmp_path / "old", stream=old))
    assert not FrozenList.of(reports(tmp_path / "shadow", header=shadow))
    assert not FrozenList.of(
        reports(tmp_path / "local", "items(iter(lines))", header=local)
    )
    assert not FrozenList.of(reports(tmp_path / "marked", exceptions=waiver))
