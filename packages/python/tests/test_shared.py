from functools import partial
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.values import Failed, Passed, Verdict
from checks.languages.policies import policed
from checks.languages.repository import repository_checks
from checks.runtime.runner import defer
from standards_testkit.helpers import entry
from standards_testkit.shells import context, log
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import (
    repository,
    track,
    tracked_project,
    write,
)
from std.collections import FrozenOrderedDict
lazy from checks.plan.declaration import Check, Context

from standards_python.languages import python
from tests.cases import EXAMPLE

PASSED: Final = "All checks passed\n"


PROBE: Final = "ab12"


TAG: Final = f"[DEBUG-{PROBE}]"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


def exceptions(given: Context) -> Check:
    policy = partial(
        defer(policed),
        standard=python.STANDARD_POLICY,
    )
    scan = partial(defer(python.scanned), files=())
    first, *_ = repository_checks(
        given,
        policy=policy,
        scan=scan,
    )
    return first


def test_exceptions_passes_a_project_that_keeps_the_policy(
    tmp_path: Path,
) -> None:
    given = context(
        tracked_project(tmp_path / "project", files=EXAMPLE), logs=tmp_path
    )
    check = exceptions(given)
    assert (check.name, check.tools) == ("exceptions", ())
    assert ran(check, given=given) == Verdict(status=Passed())
    assert log(given, check="exceptions") == PASSED


def test_exceptions_reads_the_sources_and_the_exceptions_of_the_project(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "app.py": f"VALUE = 1  # {TAG}\n",
            "exceptions.toml": entry("gone.py", rule="comment"),
        }),
    )
    track(root / "exceptions.toml")
    given = context(root)
    verdict = ran(exceptions(given), given=given)
    assert isinstance(verdict.status, Failed)
    found = log(given, check="exceptions")
    assert "app.py:1: " in found
    assert "exceptions.toml (gone.py, comment)" in found


def test_exceptions_reports_a_file_it_cannot_decode(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"pyproject.toml": "[tool\n"}))
    given = context(root)
    verdict = ran(exceptions(given), given=given)
    assert isinstance(verdict.status, Failed)
    (line,) = log(given, check="exceptions").splitlines()
    assert line.startswith("exceptions: ")
    assert "pyproject.toml" in line
    assert "Invalid TOML" in line


def test_exceptions_reports_a_source_that_is_not_utf8(root: Path) -> None:
    _ = (root / "app.py").write_bytes(b'VALUE = "\xe9"\n')
    given = context(root)
    verdict = ran(exceptions(given), given=given)
    assert isinstance(verdict.status, Failed)
    diagnostic = log(given, check="exceptions")
    assert "app.py is not UTF-8:" in diagnostic
    assert "at byte 9" in diagnostic
