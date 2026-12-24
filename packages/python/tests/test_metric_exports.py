from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available
from standards_python.rules import std_api, symbol_rules
from tests.symbols import in_memory

FILE: Final = PurePosixPath("src/measure.py")
API: Final = """\
def gauge(name, value, *, attributes): ...
def counter(name, *, delta, attributes): ...
def write_metrics(service, *, root): ...
"""
PREAMBLE: Final = """\
import json
from json import dumps as render
from checks.runtime.publication import published as emit
from std.files import write as save
from std.collections import FrozenList as Items, FrozenOrderedDict as Fields
"""
POINTS: Final = """\
def export(path, counts):
    points = Items(point(count) for count in counts)
    gauge = Fields.of({"dataPoints": points})
    metric = Fields[str, object].of({"name": "survivors", "gauge": gauge})
    scope = Fields.of({"metrics": Items((metric,))})
    batch = Fields.of({"scopeMetrics": Items((scope,))})
    payload = Fields.of({"resourceMetrics": Items((batch,))})
    line = render(payload, default=dict) + "\\n"
    append = emit(path, data=line.encode(), mode="append")
    return append
"""
GAUGE: Final = '{"name": "m", "gauge": {"dataPoints": [{"asInt": "0"}]}}'
DELTA: Final = '{"name": "x", "sum": {"aggregationTemporality": 1, "isMonotonic": True, "dataPoints": rows}}'
WRITER: Final = """\
def report(path, rows):
    metrics = [READING]
    event = {"resourceMetrics": [{"scopeMetrics": [{"metrics": metrics}]}]}
    with open(path, "a") as stream:
        stream.write(json.dumps(event))
"""


def diagnostics(
    root: Path,
    source: str,
    *,
    api: str = API,
    path: PurePosixPath = FILE,
    exceptions: str = "",
) -> Iterator[int]:
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/telemetry.py": api,
            "std/files.py": "def write(target, *, mode): ...\n",
            "std/collections.py": "class FrozenList: ...\nclass FrozenOrderedDict:\n    def of(self, value): ...\n",
            "checks/__init__.py": "",
            "checks/runtime/__init__.py": "",
            "checks/runtime/publication.py": "def published(path, *, data, mode): ...\n",
        }),
    )
    given = available(context(root), role=None, requested=std_api.SYMBOL_APIS)
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({path: PREAMBLE + source}),
        exceptions=load(exceptions),
        selection=in_memory(root),
        policy=symbol_rules.Policy(provided=given),
    ).outcome()
    return (f.line or 0 for f in outcome.findings if f.rule == "metric-export")


@pytest.mark.parametrize(
    "source",
    FrozenList((
        POINTS,
        POINTS.replace('{"name":', '{**attributes, "name":'),
        WRITER.replace("READING", GAUGE),
        WRITER.replace("READING", DELTA),
        WRITER.replace("READING", f"{GAUGE}, {DELTA}").replace(
            'open(path, "a")', 'path.open(mode="at")'
        ),
        WRITER.replace("READING", GAUGE).replace(
            "stream.write(json.dumps(event))", "json.dump(event, stream)"
        ),
        POINTS.replace(
            'emit(path, data=line.encode(), mode="append")',
            'line >> save(str, mode="append") >> path',
        ),
    )),
)
def test_resolved_finite_otlp_append_is_reported_once(
    tmp_path: Path,
    source: str,
) -> None:
    (line,) = diagnostics(tmp_path, source)
    assert line > len(PREAMBLE.splitlines())


@pytest.mark.parametrize(
    "metric",
    FrozenList((
        '{"name": "m", "histogram": {"dataPoints": rows}}',
        '{"name": "m", "gauge": {"attributes": rows}}',
        '{"name": "m", "sum": {"dataPoints": rows}}',
        DELTA.replace(": 1", ": 2"),
        GAUGE.replace('"gauge":', '"histogram": {}, "gauge":'),
        DELTA.replace("True", "False"),
        DELTA.replace("True", "1"),
        DELTA.replace(": 1", ": True"),
        DELTA.replace(": 1", ": kind"),
        f'{GAUGE}, {{"histogram": {{"dataPoints": rows}}}}',
        "unknown",
    )),
)
def test_unsupported_or_mixed_sums_are_not_converted_to_deltas(
    tmp_path: Path,
    metric: str,
) -> None:
    observed = diagnostics(tmp_path, WRITER.replace("READING", metric))
    assert not FrozenList(observed)


@pytest.mark.parametrize(
    "source",
    FrozenList((
        POINTS.replace('"scopeMetrics"', '"scopes"'),
        POINTS.replace('"resourceMetrics"', '"metadata"'),
        POINTS.replace("render(payload", "render(batch"),
        POINTS.replace("line.encode()", "message"),
        POINTS.replace('mode="append"', 'mode="truncate"'),
        POINTS.replace("path, counts", "path, counts, render"),
        POINTS.replace("path, counts", "path, counts, emit"),
        POINTS.replace("path, counts", "path, counts, Fields"),
        POINTS.replace(
            "line = render(payload, default=dict)", "line = payload"
        ),
        POINTS.replace(
            'emit(path, data=line.encode(), mode="append")', "analyse(line)"
        ),
        WRITER.replace("READING", GAUGE).replace('"a"', '"w"'),
        WRITER.replace("READING", GAUGE).replace("stream.write", "other.write"),
        WRITER.replace("READING", GAUGE).replace(
            "path, rows", "path, rows, open"
        ),
        WRITER.replace("READING", GAUGE).replace(
            "stream.write", "while True:\n            stream.write"
        ),
        WRITER
        .replace("READING", GAUGE)
        .replace(
            "stream.write", "async for row in rows:\n            stream.write"
        )
        .replace("def report", "async def report"),
        "batch = json.loads(data)\nfor row in batch['resourceMetrics']:\n    read(row['scopeMetrics'])",
        "emit(path, data=render({'resourceMetrics': []}), mode='append')",
    )),
)
def test_unconnected_reader_or_open_ended_export_stays_clear(
    tmp_path: Path,
    source: str,
) -> None:
    assert not FrozenList(diagnostics(tmp_path, source))


def test_only_guide_projects_with_the_metric_consumer(tmp_path: Path) -> None:
    spans = diagnostics(
        tmp_path, POINTS, api=API.replace("write_metrics", "written")
    )
    assert not FrozenList(spans)
    no_counter = diagnostics(
        tmp_path, POINTS, api=API.replace("counter", "total")
    )
    assert not FrozenList(no_counter)
    fixture = diagnostics(
        tmp_path, POINTS, path=PurePosixPath("tests/test_writer.py")
    )
    assert not FrozenList(fixture)
    assert not available(
        context(tmp_path), role="runtime", requested=std_api.SYMBOL_APIS
    )


def test_named_exception_covers_one_export(tmp_path: Path) -> None:
    note = entry(str(FILE), rule="metric-export")
    both = POINTS + WRITER.replace("READING", DELTA)
    (line,) = diagnostics(
        tmp_path, both, exceptions=note + 'names = ["export"]\n'
    )
    assert line > len((PREAMBLE + POINTS).splitlines())
