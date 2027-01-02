from pathlib import Path
from typing import Final

import pytest
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.runner import (
    FakeLanguage,
    appended,
    calls,
    read,
    recorded,
    run_fake,
    started,
    write,
)
from standards_testkit.shells import faked
from std.collections import FrozenList
from std.record import amend, to

from checks.plan.declaration import Finished, Invocation
from checks.plan.package import Run
from checks.plan.selection import Selection
from tests.runner_data import reported_sync, unstaged

PLAYED: Final = """\
[[check]]
name = "played"
command = ["tools/runner", "played", "--at=$NODE"]
tools = ["NODE"]
cases = "runs.toml"
reads = ["app.py"]
"""


FIRST_RUN: Final = """\
[[case]]
name = "vents"
arguments = ["5/12-20"]
paths = ["a"]
"""


SECOND_RUN: Final = """\
[[case]]
name = "raster"
paths = ["b"]
"""


def played(work: Path) -> Path:
    project = work / "project"
    write(project / "checks.toml", text=PLAYED)
    write(project / "tools/runner", text="run the selected case\n")
    manifest = project / "runs.toml"
    write(manifest, text=FIRST_RUN + SECOND_RUN)
    return manifest


def test_case_arguments_and_identities_are_distinct(
    work: Path,
) -> None:
    _ = played(work)
    first, second = run_fake(work, fake=()).checks
    assert (first.check, second.check) == ("played.vents", "played.raster")
    assert first.key
    assert second.key
    assert first.key != second.key
    assert read(work / "logs/played.vents.log").startswith(
        "tools/runner played --at=26.13.1 5/12-20\n"
    )
    assert read(work / "logs/played.raster.log").startswith(
        "tools/runner played --at=26.13.1 raster\n"
    )
    assert calls(work) == ("tools/runner", "tools/runner")


def test_case_keys_follow_their_inputs_across_reordering(work: Path) -> None:
    manifest = played(work)
    first, second = run_fake(work, fake=()).checks
    assert calls(work) == ("tools/runner", "tools/runner")
    write(manifest, text=SECOND_RUN + FIRST_RUN)
    assert FrozenList.of(run_fake(work, fake=()).statuses()) == (
        ("played.raster", ".", "recorded"),
        ("played.vents", ".", "recorded"),
    )
    assert not calls(work)
    write(work / "project/a/lib.py", text="A = 9\n")
    reused, changed = run_fake(work, fake=()).checks
    assert (reused.status, reused.key) == ("recorded", second.key)
    assert changed.status == "passed"
    assert changed.key != first.key
    assert calls(work) == ("tools/runner",)
    verified = run_fake(work, fake=(), selection=Selection(mode="verify"))
    assert verified.status == 0
    assert FrozenList.of(verified.statuses()) == (
        ("played.raster", ".", "recorded"),
        ("played.vents", ".", "recorded"),
    )
    assert not calls(work)


@pytest.mark.parametrize("input_name", FrozenList("tools/runner", "app.py"))
def test_case_keys_include_the_runner_and_shared_reads(
    work: Path,
    input_name: str,
) -> None:
    _ = played(work)
    assert run_fake(work, fake=()).status == 0
    assert calls(work) == ("tools/runner", "tools/runner")
    write(work / "project" / input_name, text="UPDATED = 1\n")
    assert FrozenList.of(run_fake(work, fake=()).statuses()) == (
        ("played.vents", ".", "passed"),
        ("played.raster", ".", "passed"),
    )
    assert calls(work) == ("tools/runner", "tools/runner")


def test_a_manifest_edit_rekeys_only_the_changed_selector(work: Path) -> None:
    manifest = played(work)
    first, second = run_fake(work, fake=()).checks
    assert calls(work) == ("tools/runner", "tools/runner")
    write(manifest, text=FIRST_RUN.replace("5/12-20", "5/12-42") + SECOND_RUN)
    verification = run_fake(work, fake=(), selection=Selection(mode="verify"))
    assert verification.status != 0
    assert not calls(work)
    changed, kept = run_fake(work, fake=()).checks
    assert changed.key != first.key
    assert (kept.key, kept.status) == (second.key, "recorded")
    assert calls(work) == ("tools/runner",)
    write(manifest, text=SECOND_RUN)
    [remaining] = run_fake(work, fake=()).checks
    assert (remaining.key, remaining.status) == (second.key, "recorded")
    assert not calls(work)


@pytest.mark.parametrize(
    "document",
    FrozenList(
        "",
        "[[case]",
        "case = []",
        FIRST_RUN + FIRST_RUN,
        FIRST_RUN.replace("vents", "../outside"),
        FIRST_RUN.replace("paths", "path"),
        FIRST_RUN.replace("5/12-20", ""),
        FIRST_RUN.replace('["a"]', '["absent"]'),
        FIRST_RUN.replace('["a"]', '["../a"]'),
        FIRST_RUN.replace('["a"]', '"a"'),
    ),
)
def test_a_bad_case_manifest_stops_planning(work: Path, document: str) -> None:
    write(played(work), text=document)
    rejected = run_fake(work, fake=())
    assert rejected.status == 2
    assert rejected.run.errors
    assert_lines_name_the_fix(rejected.run.errors)
    assert not calls(work)


def test_a_case_manifest_must_be_tracked(work: Path) -> None:
    write(work / "project/checks.toml", text=PLAYED)
    write(work / "project/tools/runner", text="ready\n")
    unstaged(work / "project/runs.toml", text=FIRST_RUN)
    rejected = run_fake(work, fake=())
    assert rejected.status == 2
    assert "runs.toml" in next(iter(rejected.run.errors))
    assert not calls(work)


@pytest.mark.parametrize("status", FrozenList(0, 1))
def test_a_case_reports_every_difference_and_keeps_no_pass(
    work: Path,
    status: int,
) -> None:
    write(played(work), text=FIRST_RUN)
    begun = started(work, fake=FakeLanguage(declared=FrozenList()))

    def differences(_: Invocation) -> Finished:
        return Finished(
            status=status,
            stdout=b"checks-finding: vents differ\nprogress\nchecks-finding: raster differs\n",
        )

    tools = faked(differences)
    observed = reported_sync(work, begun=amend(begun, to(Run, tools=tools)))
    [failed] = observed.checks
    assert failed.status == "failed"
    assert FrozenList.of(f.message for f in failed.findings) == (
        "vents differ",
        "raster differs",
    )
    assert not recorded(work)
    unproven = run_fake(work, fake=(), selection=Selection(mode="verify"))
    assert unproven.status != 0
    assert not calls(work)


@pytest.mark.parametrize("name", FrozenList("runs.toml", "checks.toml"))
def test_a_changed_case_declaration_cannot_publish_a_pass(
    work: Path,
    name: str,
) -> None:
    write(played(work), text=FIRST_RUN)
    begun = started(work, fake=FakeLanguage(declared=FrozenList()))

    def editing(_: Invocation) -> Finished:
        appended("\n", path=work / "project" / name)
        return Finished(status=0)

    tools = faked(editing)
    report = reported_sync(work, begun=amend(begun, to(Run, tools=tools)))
    assert report.status != 0
    assert any("case declaration" in error for error in report.run.errors)
    assert not recorded(work)


@pytest.mark.parametrize(
    "bad",
    FrozenList(
        'cases = "missing.toml"',
        'cases = "/outside.toml"',
        'cases = "../outside.toml"',
        'cases = "runs*.toml"',
        "cases = true",
        "cases = []",
        'cases = ""',
    ),
)
def test_an_invalid_manifest_reference_cannot_fall_back_to_one_command(
    work: Path,
    bad: str,
) -> None:
    _ = played(work)
    write(
        work / "project/checks.toml",
        text=PLAYED.replace('cases = "runs.toml"', bad),
    )
    rejected = run_fake(work, fake=())
    assert rejected.status == 2
    assert_lines_name_the_fix(rejected.run.errors)
    assert not calls(work)


def test_a_case_without_any_paths_still_depends_on_the_entire_part(
    work: Path,
) -> None:
    write(played(work), text='[[case]]\nname = "whole"\n')
    write(
        work / "project/checks.toml",
        text=PLAYED.replace('reads = ["app.py"]', ""),
    )
    [first] = run_fake(work, fake=()).checks
    write(work / "project/a/lib.py", text="A = 42\n")
    [again] = run_fake(work, fake=()).checks
    assert again.status == "passed"
    assert first.key != again.key
    assert calls(work) == ("tools/runner", "tools/runner")
