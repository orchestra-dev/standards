from json import dumps
from pathlib import Path, PurePosixPath

from checks.base.values import Outcome
from standards_testkit.helpers import entry, excepted, load, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok

from standards_python.languages.tool_reports import (
    ruff_scanned,
    ruff_violations,
)
from standards_python.rules.tool_config import RuffRun, ruff_stale


def ruff_run(files: str, report: str, cwd: Path) -> RuffRun:
    return RuffRun(
        scanned=FrozenList(ruff_scanned(files, root=cwd)),
        report=ruff_violations(report, root=cwd),
    )


def test_ruff_live_selectors_and_stale_entries_follow_checked_paths() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": (
            entry("src/**", rule="F")
            + entry("src/a.py", rule="unused-import")
            + entry("src/a.py", rule="E501")
            + entry("src/skipped.py", rule="unused-import")
        ),
    })
    found = dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": "F401",
                "name": "unused-import",
                "message": "unused",
                "filename": "/work/src/a.py",
                "location": None,
            }),
        )),
        default=dict,
    )
    tracked = (PurePosixPath("src/a.py"), PurePosixPath("src/skipped.py"))
    ran = ruff_run("/work/src/a.py\n", found, Path("/work"))
    reported = ruff_stale(ran, tracked=tracked, exceptions=excepted(texts))
    outcome = ok(reported)
    assert outcome.status == 1
    (stale, summary) = outcome.lines
    assert "exceptions.toml (src/a.py, E501)" in stale
    assert summary == "Found 1 issues"
    empty = ruff_run("/work/src/a.py\n", "[]", Path())
    exceptions = load(None)
    clean = ok(
        ruff_stale(
            empty,
            tracked=tracked,
            exceptions=exceptions,
        ),
    )
    assert clean == Outcome()


def test_ruff_skips_entries_over_a_file_it_could_not_parse() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/**", rule="E501")
        + entry("src/a.py", rule="ALL"),
    })
    found = dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": "F401",
                "name": "unused-import",
                "message": "unused",
                "filename": "/work/src/a.py",
                "location": None,
            }),
            FrozenOrderedDict.of({
                "code": "invalid-syntax",
                "name": None,
                "message": "bad",
                "filename": "/work/src/b.py",
                "location": None,
            }),
        )),
        default=dict,
    )
    ran = ruff_run("/work/src/a.py\n/work/src/b.py\n", found, Path("/work"))
    outcome = ruff_stale(
        ran,
        tracked=(PurePosixPath("src/a.py"), PurePosixPath("src/b.py")),
        exceptions=excepted(texts),
    )
    assert outcome == Ok(Outcome())
