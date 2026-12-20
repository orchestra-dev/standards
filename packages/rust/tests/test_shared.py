from dataclasses import replace
from functools import partial
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.values import Failed, Passed, Verdict
from checks.languages.policies import policed
from checks.languages.repository import repository_checks
from checks.languages.scanning import scanned
from checks.runtime.runner import defer
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import NO_REPOSITORY
from standards_testkit.shells import context, log
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import repository, tracked, write
from std.collections import FrozenOrderedDict
lazy from checks.plan.declaration import Check, Context

from standards_rust.languages import rust
from tests.texts import DECODERS

PASSED: Final = "All checks passed\n"


PROBE: Final = "ab12"


TAG: Final = f"[DEBUG-{PROBE}]"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


def exceptions(given: Context) -> Check:
    policy = partial(
        defer(policed), standard=rust.STANDARD_POLICY, decoders=DECODERS
    )
    first, *_ = repository_checks(
        given,
        policy=policy,
        scan=partial(defer(scanned), scans=rust.rule_scans),
    )
    return first


def test_exceptions_reports_a_tracked_file_git_ignores(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({"part/kept.log": "", "other/kept.log": ""}),
    )
    tracked(root)
    write(root, files=FrozenOrderedDict.of({".gitignore": "*.log\n"}))
    given = context(root / "part")
    assert ran(exceptions(given), given=given) == Verdict(status=Failed())
    finding, summary = log(given, check="exceptions").splitlines()
    assert finding.startswith("kept.log: git ignores this tracked file")
    assert_names_the_fix(finding)
    assert summary == "Found 1 issues"


def test_exceptions_runs_out_of_git(tmp_path: Path) -> None:
    (tmp_path / "logs").mkdir()
    write(
        tmp_path / "work",
        files=FrozenOrderedDict.of({
            "app.rs": f"const VALUE: u8 = 1; // {TAG}\n"
        }),
    )
    given = replace(context(tmp_path / "work"), snapshot=NO_REPOSITORY)
    assert ran(exceptions(given), given=given) == Verdict(status=Passed())
    assert log(given, check="exceptions") == PASSED
