from pathlib import Path, PurePosixPath
from typing import Final

from checks.base.git_index import Entry, Snapshot, project_entries
from checks.base.values import Finding
from standards_testkit.helpers import NO_REPOSITORY, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok

from standards_typescript.rules.format_scopes import (
    config_flags,
    selected_paths,
)
from standards_typescript.rules.node_commands import (
    NPX,
    stryker_argv,
    vitest_argv,
)
from tests.texts import refusal, vitest_report

PATHS: Final = FrozenList(
    map(PurePosixPath, ("a.ts", "web/b.ts", "api/c.ts", "README.md"))
)
OWNERS: Final = FrozenOrderedDict.of({
    PurePosixPath("a.ts"): ".",
    PurePosixPath("web/b.ts"): "web",
    PurePosixPath("api/c.ts"): "api",
})


def test_no_selection_formats_every_path() -> None:
    assert selected_paths(PATHS, owners=OWNERS, selected=()) == PATHS


def test_a_selection_formats_its_packages_and_the_unowned_paths() -> None:
    assert selected_paths(PATHS, owners=OWNERS, selected=("web",)) == (
        PurePosixPath("web/b.ts"),
        PurePosixPath("README.md"),
    )
    assert selected_paths(PATHS, owners=OWNERS, selected=("web", ".")) == (
        PurePosixPath("a.ts"),
        PurePosixPath("web/b.ts"),
        PurePosixPath("README.md"),
    )
    assert selected_paths(PATHS, owners=OWNERS, selected=("other",)) == (
        PurePosixPath("README.md"),
    )


def test_the_standard_oxfmt_config_applies_only_without_a_project_one() -> None:
    assert config_flags(FrozenList(), standard="/s/.oxfmtrc.json") == (
        "--config=/s/.oxfmtrc.json",
    )
    assert (
        config_flags(
            FrozenList((".oxfmtrc.json",)), standard="/s/.oxfmtrc.json"
        )
        == ()
    )


def test_vitest_runs_every_case_under_the_full_mode() -> None:
    assert NPX == ("npx", "--no-install")
    assert vitest_argv(".cache/vitest.config.ts", report="r.json") == (
        "npx",
        "--no-install",
        "vitest",
        "run",
        "--config=.cache/vitest.config.ts",
        "--mode",
        "full",
        "--reporter=verbose",
        "--reporter=json",
        "--outputFile.json=r.json",
        "--includeTaskLocation",
    )


def test_stryker_runs_its_config() -> None:
    assert stryker_argv("s.json") == (
        "npx",
        "--no-install",
        "stryker",
        "run",
        "s.json",
    )


def test_a_missing_vitest_report_has_no_findings() -> None:
    assert ok(vitest_report(None, PurePosixPath("/root"))) == ()
    report = """{"testResults": [{
        "name": "/root/a.test.ts",
        "status": "failed",
        "assertionResults": [],
        "message": "boom"
    }]}"""
    assert ok(vitest_report(report, PurePosixPath("/root"))) == (
        Finding(rule="vitest", message="boom", path=PurePosixPath("a.test.ts")),
    )
    assert refusal(vitest_report("", PurePosixPath("/root")))


def test_a_failed_test_reports_the_first_line_of_its_first_failure() -> None:
    report = """{"testResults": [{
        "name": "/root/a.test.ts",
        "status": "failed",
        "assertionResults": [
            {"fullName": "a", "status": "failed"},
            {
                "fullName": "b",
                "status": "failed",
                "failureMessages": ["\\n expected 1\\n at a.ts\\n", "c"],
                "location": {"line": 7}
            },
            {"fullName": "c", "status": "passed"}
        ]
    }]}"""
    assert ok(vitest_report(report, PurePosixPath("/root"))) == (
        Finding(rule="vitest", message="a", path=PurePosixPath("a.test.ts")),
        Finding(
            rule="vitest",
            message="b: expected 1",
            path=PurePosixPath("a.test.ts"),
            line=7,
        ),
    )


def test_a_test_file_failing_without_a_message_says_it_failed() -> None:
    report = """{"testResults": [{
        "name": "/root/a.test.ts",
        "status": "failed",
        "assertionResults": [],
        "message": " "
    }]}"""
    assert ok(vitest_report(report, PurePosixPath("/root"))) == (
        Finding(
            rule="vitest",
            message="the test file failed",
            path=PurePosixPath("a.test.ts"),
        ),
    )


def test_project_entries_are_empty_without_a_snapshot() -> None:
    inner = Entry(path=PurePosixPath("sub/a.ts"), mode="100644", blob="a" * 40)
    outer = Entry(path=PurePosixPath("b.ts"), mode="100644", blob="b" * 40)
    taken = Snapshot(
        root=Path("/work"),
        prefix="sub/",
        tree="tree",
        index=FrozenList(),
        worktree=FrozenList((inner, outer)),
        ignored=FrozenList(),
    )
    assert project_entries(NO_REPOSITORY) == ()
    assert project_entries(Ok(taken)) == (
        Entry(path=PurePosixPath("a.ts"), mode="100644", blob="a" * 40),
    )
