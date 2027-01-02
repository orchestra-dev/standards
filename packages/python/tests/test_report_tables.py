from ast import parse
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import indexed
from standards_python.rules.report_tables import findings
from standards_python.rules.symbol_rules import run

FILE: Final = PurePosixPath("tool.py")
PRELUDE: Final = """\
import sys
import time
from builtins import print as emit
from datetime import datetime
from sys import stdout as out
from time import monotonic as tick

started = tick()
seconds = time.monotonic() - started
label = "stage"
row = f"{label} | {seconds:.2f}"
"""


def reports(text: str) -> Iterator[str]:

    tree = parse(PRELUDE + text)
    root = Path.cwd()
    return (
        str(found.scope)
        for found in findings(
            tree, kinds=indexed(tree, FILE, root=root), path=root / FILE
        )
    )


@pytest.mark.parametrize(
    "text",
    FrozenList(
        'print(f"{label} | {tick() - started:.2f}")',
        "emit(row)",
        "out.write(row)",
        'sys.stderr.write(f"{label}\\t{seconds}\\n")',
        'print(label, seconds, sep=" | ", file=sys.stderr)',
        'print(label, "|", seconds)',
        'print(label, seconds, sep="\\t", file=None)',
        'print(f"{label:<10}{seconds:>8.2f}")',
        'print(f"{label:12} {seconds:8.4f}")',
        'print(" | ".join((label, str(seconds))))',
        'print("\\n".join(f"{tag} | {seconds}" for tag in labels))',
        'begin = time.perf_counter_ns()\nprint(f"work | {time.perf_counter_ns() - begin}")',
        'begin = datetime.now()\nprint(f"work | {(datetime.now() - begin).total_seconds()}")',
        'ended = tick()\nprint(f"{label} | {(ended - started)*1000}")',
        "def render():\n    return row\nprint(render())",
    ),
)
def test_measured_columns_are_reported_once(text: str) -> None:
    assert FrozenList.of(reports(text)) == ("no-report-tables",)


@pytest.mark.parametrize(
    "text",
    FrozenList(
        'print("name | time")',
        'print(f"{label} | {time.time()}")',
        'print(f"{label} | {started + 60}")',
        'print(f"{label} | {tick() - 5}")',
        'print(f"{label} | {datetime.now()}")',
        'print(f"{label} | {len(entries)}")',
        'print(f"{name:<20} {sum(prices):>10.2f}")',
        'print(f"{label} took {seconds:.2f} seconds")',
        'print(f"{label} | {value}\\ncompleted in {seconds:.2f}s")',
        'print(f"{label} | {price}", f"elapsed {seconds}")',
        "print(label, seconds)",
        "print(seconds)",
        "print(row, file=report)",
        "print(row, **options)",
        "print(json.dumps(row))",
        "log.write(row)",
        "def show(print): print(row)",
        "def show(out): out.write(row)",
        'def show(seconds): print(f"{label} | {seconds}")',
        'def show(tick): print(f"{label} | {tick() - started}")',
        'def show():\n    seconds = price\n    print(f"{label} | {seconds}")',
        'def show():\n    row = "ordinary"\n    print(row)',
        "def render():\n    return render()\nprint(render())",
        "def render():\n    ignored = row\n    return description\nprint(render())",
        'print("deadline", tick() + timeout, sep=" | ")',
        'print(f"{label} | {estimated - actual}")',
        'print(f"{label} | {price}\\n{seconds}")',
        'print(" | ".join("fixed" for _ in (seconds,)))',
        'print(f"{label} | {sum(len(item) for item in rows)}", file=report)',
        'print(f"{label} | {time.time() - started}")',
        'deadline = tick() + 60\nprint(f"{label} | {deadline - tick()}")',
    ),
)
def test_ordinary_output_and_unresolved_values_are_allowed(text: str) -> None:
    assert not FrozenList.of(reports(text))


def test_nested_count_totals_reach_the_console_through_a_renderer() -> None:
    source = """
def totals(groups):
    return (len(groups), sum(len(item.errors) for item in groups))

def summary(groups):
    rows = (("groups", "errors"), totals(groups))
    lines = (" | ".join(str(n) for n in line) for line in rows)
    return "\\n".join((*lines, ""))

out.write(summary(runs))
"""
    assert FrozenList.of(reports(source)) == ("no-report-tables",)
    prices = source.replace("len(item.errors)", "item.price")
    assert not FrozenList.of(reports(prices))
    fixed = source.replace("for n in line", "for n in fixed")
    assert not FrozenList.of(reports(fixed))


def test_exception_only_applies_to_the_named_output(tmp_path: Path) -> None:
    text = (
        PRELUDE
        + """
def documented():
    print(row)

def missing():
    print(row)
"""
    )
    exception = entry("tool.py", rule="no-report-tables")
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({FILE: text}),
        exceptions=load(exception + 'names = ["documented"]\n'),
        index=partial(indexed, root=tmp_path),
    )
    [found] = outcome.findings
    assert found.rule == "no-report-tables"
    assert found.line == len(text.splitlines())
    assert "span" in found.message
    assert "Tuner" in found.message


LOGGING: Final = (
    "import logging\n"
    "from logging import info as event, getLogger as logger\n"
    "channel = logger(__name__)\n"
)


@pytest.mark.parametrize(
    "text",
    FrozenList(
        "logging.info('elapsed %s', seconds)",
        "event('elapsed %s', seconds)",
        "channel.info('time %s', seconds)",
        "channel.debug(row)",
        "def record(log: logging.Logger): log.error('elapsed %s', seconds)",
        "from logging import Logger as Output\ndef record(log: Output): log.info(row)",
        "def record(log: logging.LoggerAdapter): log.info(row)",
        "logging.Logger('build').warning(msg=row)",
        "log = logging.Logger('build')\nlog.debug(row)",
        "logger('build').warning(f'elapsed {seconds}')",
        "logging.getLogger(__name__).log(20, 'count %s', sum(len(part) for part in parts))",
        "channel.info('counts', extra={'items': sum(len(row) for row in table)})",
    ),
)
def test_report_measurements_through_telemetry_instead_of_logging(
    text: str,
) -> None:
    assert FrozenList.of(reports(LOGGING + text)) == ("telemetry-over-logging",)


@pytest.mark.parametrize(
    "text",
    FrozenList(
        "channel.info('starting build')",
        "event('now %s', tick())",
        "channel.warning('deadline %s', started + 60)",
        "channel.debug('amount %s', sum(prices))",
        "channel.info('total for order %s', len(items))",
        "def warning(channel): channel.info('time %s', seconds)",
        "def warning(logging): logging.info('time %s', seconds)",
        "def warning(event): event('time %s', seconds)",
        "logger('build').setLevel(seconds)",
        "other.getLogger().warning(row)",
        "def record(log: other.Logger): log.info(row)",
        "logger('build').info('ok', stacklevel=seconds)",
        "def record(log: logging.Logger): log.info('count %s', len(rows))",
        "logger('app').info('start', extra={'deadline': started + timeout})",
    ),
)
def test_logging_keeps_messages_and_unproven_receivers(text: str) -> None:
    assert not FrozenList.of(reports(LOGGING + text))


def test_exception_for_one_logger_preserves_other_measurements(
    tmp_path: Path,
) -> None:
    text = (
        PRELUDE
        + LOGGING
        + """
def documented():
    channel.info(row)

def missing():
    channel.info(row)
"""
    )
    exception = entry("tool.py", rule="telemetry-over-logging")
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({FILE: text}),
        exceptions=load(exception + 'names = ["documented"]\n'),
        index=partial(indexed, root=tmp_path),
    )
    [found] = outcome.findings
    assert found.rule == "telemetry-over-logging"
    assert found.line == len(text.splitlines())
    assert "Effect.traced" in found.message
    assert "OpenTelemetry" in found.message
