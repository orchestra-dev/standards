from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final

import pytest
from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    plan_is_attested,
    plan_json,
)
from standards_testkit.helpers import GIT, decode_json, pin_files
from standards_testkit.runner import FakeLanguage, controlled, loadable
from standards_testkit.shells import cache_at, committed, shell
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Ok
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.values import Passed, Reason, Skipped, Verdict
from checks.cli import commanded
from checks.plan.declaration import Check, Command, Context, Whole
from checks.plan.stream import CheckLine
from checks.plan.units import PerFile, Units
from checks.runtime.git import git, repository, resolved
from checks.runtime.runner import defer
lazy from checks.runtime.package import Loader

TRIM: Final = Check(
    name="trim",
    run=Command(argv=FrozenList(("unused",))),
    checkers=FrozenList(),
)
OMITTED: Final = Check(
    name="omitted",
    run=Verdict(status=Skipped(reason=Reason(text="fixture"))),
    checkers=FrozenList(),
)
LANGUAGES: Final = FrozenOrderedDict.of({
    "python": partial(
        loadable, FakeLanguage(declared=FrozenList((TRIM, OMITTED)))
    ),
})
PARTS: Final = """\
[[part]]
language = "python"
path = "one"

[[part]]
language = "python"
path = "two"
"""
ROOT_PART: Final = '[[part]]\nlanguage = "python"\npath = "."\n'
INVALID: Final = 2
RUN_NOTES: Final = "refs/notes/librarian-runs"


def check_lines(output: str) -> OrderedSequence[CheckLine]:
    return FrozenList(
        decode_json(line, schema=CheckLine)
        for line in output.splitlines()
        if line.startswith('{"language":')
    )


def test_outcome_plan_lists_all_keys_even_without_observations(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PARTS,
            "one/a.py": "VALUE = 1\n",
            "two/b.py": "VALUE = 2\n",
        }),
    )
    given = shell(
        project,
        profile=controlled("checks.toml"),
        known=LANGUAGES,
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("verify",)) == 1
    lines = check_lines(capsys.readouterr().out)
    assert sorted(each.status for each in lines) == [
        "skipped",
        "skipped",
        "unproven",
        "unproven",
    ]
    keys = FrozenList(
        sorted(key for each in lines if (key := each.key) is not None)
    )
    assert commanded(given, given=("outcome-plan", commit)) == 0
    output = capsys.readouterr().out
    actual = decode_json(output, schema=OutcomePlan)
    assert actual == OutcomePlan(commit=commit, keys=keys, version=1)
    assert output == plan_json(actual)
    repo = repository(project)
    assert isinstance(repo, Ok)
    assert plan_is_attested(repo.value, actual)
    empty = replace(actual, keys=FrozenList())
    assert not plan_is_attested(repo.value, empty)


@pytest.mark.parametrize(
    "change",
    FrozenList((
        "staged",
        "unstaged",
        "untracked",
        "wrong-commit",
        "--assume-unchanged",
        "--skip-worktree",
    )),
)
def test_outcome_plan_refuses_a_different_tree(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    change: str,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PARTS,
            "one/a.py": "VALUE = 1\n",
            "two/b.py": "VALUE = 2\n",
        }),
    )
    match change:
        case "staged" | "unstaged":
            _ = (project / "one/a.py").write_text(
                "VALUE = 3\n", encoding="utf-8"
            )
            if change == "staged":
                _ = git(GIT, "add", "one/a.py", directory=str(project))
        case "untracked":
            _ = (project / "one/other.py").touch()
        case "--assume-unchanged" | "--skip-worktree":
            _ = git(
                GIT, "update-index", change, "one/a.py", directory=str(project)
            )
        case _:
            pass
    revision = "0" * len(commit) if change == "wrong-commit" else commit
    given = shell(
        project,
        known=LANGUAGES,
        environment=GIT,
        profile=controlled("checks.toml"),
    )
    assert commanded(given, given=("outcome-plan", revision)) == INVALID
    actual = capsys.readouterr()
    assert not actual.out
    assert "outcome-plan" in actual.err


def test_a_part_with_an_invalid_check_blocks_the_entire_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": f'{PARTS}checks = ["missing"]\n',
            "one/a.py": "VALUE = 1\n",
            "two/b.py": "VALUE = 2\n",
        }),
    )
    given = shell(
        project,
        profile=controlled("checks.toml"),
        known=LANGUAGES,
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("outcome-plan", commit)) == INVALID
    actual = capsys.readouterr()
    assert not actual.out
    assert "two: the part names the check missing" in actual.err
    repo = repository(project)
    assert isinstance(repo, Ok)
    assert not plan_is_attested(
        repo.value, OutcomePlan(commit=commit, keys=FrozenList())
    )


def test_a_fresh_checkout_plan_fetches_run_notes_before_outcomes_exist(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    commit = committed(
        source,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            "app.py": "VALUE = 1\n",
        }),
    )
    origin = str(tmp_path / "origin.git")
    project = tmp_path / "project"
    _ = git(GIT, "init", "-q", "--bare", origin, directory=str(tmp_path))
    _ = git(
        GIT,
        "notes",
        "--ref",
        RUN_NOTES,
        "add",
        "-m",
        "fixture",
        directory=str(source),
    )
    _ = git(
        GIT,
        "push",
        "-q",
        origin,
        "HEAD:refs/heads/main",
        RUN_NOTES,
        directory=str(source),
    )
    _ = git(
        GIT,
        "clone",
        "-q",
        "--branch",
        "main",
        origin,
        str(project),
        directory=str(tmp_path),
    )
    assert resolved(project, revision=RUN_NOTES) is None
    given = shell(
        project,
        profile=controlled("checks.toml"),
        known=LANGUAGES,
        environment=GIT
        | cache_at(tmp_path / "cache")
        | FrozenOrderedDict.of({"LIBRARIAN_OUTCOME_SCOPE": "main"}),
    )
    assert commanded(given, given=("outcome-plan", commit)) == 0
    assert decode_json(capsys.readouterr().out, schema=OutcomePlan).keys
    expected = resolved(source, revision=RUN_NOTES)
    assert expected is not None
    assert resolved(project, revision=RUN_NOTES) == expected


def test_an_unavailable_origin_prevents_an_outcome_plan(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit = committed(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            "app.py": "VALUE = 1\n",
        }),
    )
    origin = str(tmp_path / "absent.git")
    _ = git(GIT, "remote", "add", "origin", origin, directory=str(tmp_path))
    given = shell(tmp_path, known=LANGUAGES, environment=GIT)
    assert commanded(given, given=("outcome-plan", commit)) == INVALID
    captured = capsys.readouterr()
    assert not captured.out
    assert "could not load run notes" in captured.err


def fixture_checks(*checks: Check) -> OrderedMapping[str, Loader]:
    return FrozenOrderedDict.of({
        "python": partial(loadable, FakeLanguage(declared=FrozenList(checks))),
    })


@defer
def run_mutation(_: Context) -> Verdict:
    return Verdict(status=Passed())


def test_plan_covers_current_aggregate_mutation_keys(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            "app.py": "def ready():\n    return True\n",
        }),
    )
    mutation = Check(
        name="mutation",
        run=Whole(run=run_mutation),
        checkers=FrozenList(),
    )
    given = shell(
        project,
        profile=controlled("checks.toml"),
        known=fixture_checks(mutation),
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("mutate",)) == 0
    (done,) = check_lines(capsys.readouterr().out)
    assert done.check == "mutation"
    assert done.key
    checked = tmp_path / "verification.json"
    assert (
        commanded(
            given,
            given=("outcome-plan", commit, "--verification-keys", str(checked)),
        )
        == 0
    )
    actual = decode_json(capsys.readouterr().out, schema=OutcomePlan)
    assert actual.keys == (done.key,)
    assert decode_json(checked.read_text(), schema=OutcomePlan) == OutcomePlan(
        commit=commit, keys=FrozenList()
    )


def test_a_new_commit_keeps_unchanged_keys_and_retires_changed_or_removed_keys(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    before = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            "unchanged.py": "UNCHANGED = 0\n",
            "edited.py": "EDITED = 1\n",
            "removed.py": "REMOVED = 2\n",
        }),
    )
    trim = replace(TRIM, units=Units(grain=PerFile()))
    given = shell(
        project,
        profile=controlled("checks.toml"),
        known=fixture_checks(trim),
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("outcome-plan", before)) == 0
    prior = decode_json(capsys.readouterr().out, schema=OutcomePlan)
    _ = git(GIT, "rm", "removed.py", directory=str(project))
    after = committed(
        project,
        files=FrozenOrderedDict.of({"edited.py": "EDITED = 3\n"}),
    )
    assert commanded(given, given=("outcome-plan", after)) == 0
    current = decode_json(capsys.readouterr().out, schema=OutcomePlan)
    assert (len(prior.keys), len(current.keys)) == (3, 2)
    assert (
        len(FrozenOrderedSet(prior.keys) & FrozenOrderedSet(current.keys)) == 1
    )


def test_uv_lock_changes_only_the_units_that_use_import_linter(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART
            + """
[[check]]
name = "imports"
command = ["lint-imports"]
tools = ["IMPORT_LINTER"]

[[check]]
name = "lint"
command = ["ruff", "check"]
tools = ["RUFF"]
""",
            "app.py": "VALUE = 1\n",
        }),
    )
    home = tmp_path / "standards"
    files = pin_files()
    write(home, files=files)
    initial = shell(
        project,
        known=LANGUAGES,
        environment=GIT,
        profile=controlled("checks.toml"),
    )
    given = replace(
        initial,
        home=home,
    )
    assert commanded(given, given=("verify",)) == 1
    before = FrozenOrderedDict(
        (unit.check, unit.key) for unit in check_lines(capsys.readouterr().out)
    )
    lock = files.get("uv.lock", "").replace(
        'name = "import-linter"\nversion = "2.17"',
        'name = "import-linter"\nversion = "2.18"',
    )
    write(home, files=FrozenOrderedDict.of({"uv.lock": lock}))
    assert commanded(given, given=("verify",)) == 1
    after = FrozenOrderedDict(
        (unit.check, unit.key) for unit in check_lines(capsys.readouterr().out)
    )
    assert before.get("imports")
    assert after.get("imports")
    assert before.get("imports") != after.get("imports")
    assert before.get("lint")
    assert before.get("lint") == after.get("lint")
