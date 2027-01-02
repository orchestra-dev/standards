from importlib.resources import files
from sys import executable
from typing import Final
lazy from pathlib import Path

from checks.runtime.process import run
from standards_testkit.helpers import decode_json
from std.collections import FrozenList, OrderedSequence

from standards_python.languages.tool_reports import RuffFinding
from standards_python.rules.drift import PYTHON_STANDARD

UNITTEST: Final = """\
import unittest


class TestTotal(unittest.TestCase):
    def test_total(self) -> None:
        total = sum((1, 1))
        self.assertTrue(total == 2)
"""
PYTEST: Final = """\
def test_total() -> None:
    total = sum((1, 1))
    assert total == 2
"""


def ruff_codes(folder: Path, text: str) -> OrderedSequence[str | None]:
    path = folder / "test_total.py"
    _ = path.write_text(text, encoding="utf-8")
    done = run(
        executable,
        "-m",
        "ruff",
        "check",
        "--no-cache",
        "--config",
        str(files("standards_python") / PYTHON_STANDARD),
        "--output-format",
        "json",
        str(path),
    )
    found = decode_json(done.stdout, schema=list[RuffFinding])
    return FrozenList.of(finding.get("code") for finding in found)


def test_the_standard_ruff_config_rejects_a_unittest_boolean_assertion(
    tmp_path: Path,
) -> None:
    assert "PT009" in ruff_codes(tmp_path, UNITTEST)


def test_a_plain_assert_that_pytest_rewrites_passes_pt009(
    tmp_path: Path,
) -> None:
    assert "PT009" not in ruff_codes(tmp_path, PYTEST)
