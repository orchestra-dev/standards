from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry
from std.collections import FrozenList, FrozenOrderedDict

from tests.installed_api import FILE, diagnostics

RULE: Final = "record-as-stream"
STREAM: Final = """\
from dataclasses import is_dataclass

def _single_input(source):
    return isinstance(source, (str, bytes)) or is_dataclass(source)

def streamed(found): ...
class Pipeline: ...
class Stream: ...
class _Pipe: ...
pipe = _Pipe()
step = Pipeline
"""
MODEL: Final = """\
from collections.abc import Collection as Rows
from std.record import record as model

@model
class Finding:
    name: str

@model
class Report(Rows[Finding]):
    rows: tuple[Finding, ...]
    def __contains__(self, item: object) -> bool: ...
    def __len__(self) -> int: ...
    def __iter__(self): ...
"""
COMMAND: Final = """\
from std.stream import Pipeline as Step, pipe, step as stage, Stream, streamed

@stage
def identify(row: Finding) -> str:
    return row.name

def report_ids(report: Report, rule_id: Step[Finding, str]):
    return report >> rule_id ^ FrozenList
"""


def reports(
    root: Path,
    command: str = COMMAND,
    *,
    models: str = MODEL,
    stream: str = STREAM,
    exceptions: str = "",
) -> Iterator[str]:
    return diagnostics(
        root,
        models + command,
        rule=RULE,
        files=FrozenOrderedDict.of({
            "std/stream.py": stream,
            "models.py": MODEL,
        }),
        exceptions=exceptions,
    )


@pytest.mark.parametrize(
    "chain",
    FrozenList(
        "report >> rule_id",
        "report >> pipe >> rule_id",
        "report >> identify",
        "Report(rows=()) >> rule_id",
    ),
)
def test_known_row_step_on_a_record_names_the_distinct_inputs(
    tmp_path: Path,
    chain: str,
) -> None:
    source = COMMAND.replace("report >> rule_id", chain)
    [message] = reports(tmp_path, source)
    assert "Finding" in message
    assert "Report" in message
    assert "streamed(report)" in message
    assert "collection field" in message


def test_the_record_and_row_can_be_imported(tmp_path: Path) -> None:
    models = "from models import Finding as Item, Report as Results\n"
    command = COMMAND.replace("Finding", "Item").replace("Report", "Results")
    [message] = reports(tmp_path, command, models=models)
    assert "Finding" in message


@pytest.mark.parametrize(
    "command",
    FrozenList(
        COMMAND.replace("Step[Finding, str]", "Step[Report, int]"),
        COMMAND.replace("Step[Finding, str]", "Step[Finding | Report, str]"),
        COMMAND.replace("Step[Finding, str]", "Step[object, str]"),
        COMMAND.replace("Step[Finding, str]", "Step[Finding, Stream[str]]"),
        COMMAND.replace("Step[Finding, str]", "Step[Finding, Unknown]"),
        COMMAND.replace("Step[Finding, str]", "Unknown"),
        COMMAND.replace("Step[Finding, str]", "Step[Unknown, str]"),
        COMMAND.replace("report >> rule_id", "report >> pipe >> summary"),
        COMMAND.replace("report >> rule_id", "report.rows >> rule_id"),
        COMMAND.replace("report >> rule_id", "streamed(report) >> rule_id"),
        COMMAND.replace("report >> rule_id", "Ok(report) >> rule_id"),
        COMMAND.replace("report: Report", "report: Rows[Finding]"),
        COMMAND.replace("from std.stream", "from custom"),
    ),
)
def test_whole_record_streams_and_unresolved_inputs_pass(
    tmp_path: Path,
    command: str,
) -> None:
    assert not FrozenList.of(reports(tmp_path, command))


def test_ordinary_and_custom_shifts_pass_and_a_missing_feature_disables_the_rule(
    tmp_path: Path,
) -> None:
    ordinary = MODEL.replace("@model\nclass Report", "class Report")
    shift = MODEL + "    def __rshift__(self, step): ...\n"
    old = STREAM.replace(" or is_dataclass(source)", "")
    waiver = entry(FILE.as_posix(), rule=RULE)
    assert not FrozenList.of(reports(tmp_path / "ordinary", models=ordinary))
    assert not FrozenList.of(reports(tmp_path / "overload", models=shift))
    assert not FrozenList.of(reports(tmp_path / "legacy", stream=old))
    assert not FrozenList.of(reports(tmp_path / "excepted", exceptions=waiver))


@pytest.mark.parametrize(
    "row",
    FrozenList("object", "Sized", "Counted"),
)
def test_a_step_accepting_the_record_and_its_rows_passes(
    tmp_path: Path,
    row: str,
) -> None:
    declared = """from collections.abc import Sized
from typing import Protocol

class Counted(Protocol):
    def __len__(self) -> int: ...

"""
    models = declared + MODEL.replace("Rows[Finding]", f"Rows[{row}]")
    command = COMMAND.replace("Step[Finding, str]", f"Step[{row}, str]")
    assert not FrozenList.of(reports(tmp_path, command, models=models))
