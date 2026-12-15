from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final
lazy from collections.abc import Mapping

import pytest
from checks.base.values import Passed, Reason, Skipped, Verdict
from checks.cli import commanded
from checks.plan.declaration import Check, Command, Context, Whole
from checks.plan.units import PerFile, Units
from checks.runtime.git import git, repository
from checks.runtime.stream import CheckLine
from librarian.shell.outcome_plans import (
    OutcomePlan,
    plan_is_attested,
    plan_json,
)
from standards_testkit.helpers import GIT, decode_json
from standards_testkit.runner import FakeLanguage, loadable
from standards_testkit.shells import cache_at, committed, shell
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok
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


def check_lines(output: str) -> FrozenList[CheckLine]:
    return FrozenList(
        decode_json(line, schema=CheckLine)
        for line in output.splitlines()
        if line.startswith('{"language":')
    )


def test_outcome_plan_lists_all_keys_even_without_observations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
        project, known=LANGUAGES, environment=GIT | cache_at(tmp_path / "cache")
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
    repo = repository(str(project))
    assert isinstance(repo, Ok)
    assert plan_is_attested(repo.value, actual)
    assert not plan_is_attested(repo.value, replace(actual, keys=FrozenList()))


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
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str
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
            commit = "0" * len(commit)
    given = shell(project, known=LANGUAGES, environment=GIT)
    assert commanded(given, given=("outcome-plan", commit)) == INVALID
    actual = capsys.readouterr()
    assert not actual.out
    assert "outcome-plan" in actual.err


def test_a_part_with_an_invalid_check_blocks_the_entire_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
        project, known=LANGUAGES, environment=GIT | cache_at(tmp_path / "cache")
    )
    assert commanded(given, given=("outcome-plan", commit)) == INVALID
    actual = capsys.readouterr()
    assert not actual.out
    assert "two: the part names the check missing" in actual.err
    repo = repository(str(project))
    assert isinstance(repo, Ok)
    assert not plan_is_attested(
        repo.value, OutcomePlan(commit=commit, keys=FrozenList())
    )


def fixture_checks(*checks: Check) -> Mapping[str, Loader]:
    return FrozenOrderedDict.of({
        "python": partial(loadable, FakeLanguage(declared=FrozenList(checks))),
    })


def run_mutation(_: Context) -> Verdict:
    return Verdict(status=Passed())


def test_plan_covers_current_aggregate_mutation_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
        known=fixture_checks(mutation),
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("mutate",)) == 0
    (done,) = check_lines(capsys.readouterr().out)
    assert done.check == "mutation"
    assert done.key
    assert commanded(given, given=("outcome-plan", commit)) == 0
    actual = decode_json(capsys.readouterr().out, schema=OutcomePlan)
    assert actual.keys == (done.key,)


def test_a_new_commit_keeps_unchanged_keys_and_retires_changed_or_removed_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
    given = shell(
        project,
        known=fixture_checks(replace(TRIM, units=Units(grain=PerFile()))),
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
    assert len(set(prior.keys).intersection(current.keys)) == 1
