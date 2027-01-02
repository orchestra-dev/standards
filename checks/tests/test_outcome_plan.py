from functools import partial
from pathlib import Path
from typing import Final

import pygit2
import pytest
from librarian.shell.outcome_plan import (
    OutcomePlan,
    Revision,
    UnitAddress,
    plan_is_attested,
    plan_json,
)
from pygit2.enums import ResetMode
from standards_testkit.helpers import GIT, decode_json, pin_files
from standards_testkit.runner import FakeLanguage, controlled, loadable
from standards_testkit.shells import cache_at, committed, shell
from standards_testkit.worktrees import track, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import settled
from std.record import amend, to
from std.result import Ok, value
from std.runtime import run
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.git_index import hidden_from_status
from checks.base.values import Passed, Reason, Skipped, Verdict
from checks.cli import commanded
from checks.plan.declaration import (
    Check,
    CheckWork,
    Command,
    Context,
    Launches,
    Whole,
)
from checks.plan.host import Shell
from checks.plan.stream import CheckLine
from checks.plan.units import PerFile, Units
lazy from checks.plan.package import Loader

TRIM: Final = Check(
    name="trim",
    run=Command(argv=FrozenList("unused")),
    checkers=FrozenList(),
)
OMITTED: Final = Check(
    name="omitted",
    run=Verdict(status=Skipped(reason=Reason(text="fixture"))),
    checkers=FrozenList(),
)
LANGUAGES: Final = FrozenOrderedDict.of({
    "python": partial(
        loadable, FakeLanguage(declared=FrozenList(TRIM, OMITTED))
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
    return FrozenList.of(
        decode_json(line, schema=CheckLine)
        for line in output.splitlines()
        if line.startswith('{"language":')
    )


def summaries(errors: str) -> OrderedSequence[str]:
    return FrozenList.of(
        line
        for line in errors.splitlines()
        if line.startswith("checks outcome-plan: ")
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
    keys = FrozenList.of(
        sorted(key for each in lines if (key := each.key) is not None)
    )
    assert commanded(given, given=("outcome-plan", commit)) == 0
    captured = capsys.readouterr()
    output = captured.out
    actual = decode_json(output, schema=OutcomePlan)
    assert actual == OutcomePlan(
        commit=Revision(commit),
        keys=FrozenList.of(UnitAddress(key) for key in keys),
        version=1,
    )
    assert summaries(captured.err) == FrozenList(
        "checks outcome-plan: one: 1 of 1 units reusable",
        "checks outcome-plan: two: 1 of 1 units reusable",
    )
    assert output == plan_json(actual)
    repo = pygit2.Repository(project)
    assert value(plan_is_attested(repo, actual) > run)
    empty = amend(actual, to(OutcomePlan, keys=FrozenList()))
    assert not value(plan_is_attested(repo, empty) > run)


@pytest.mark.parametrize(
    "change",
    FrozenList("staged", "unstaged", "untracked", "wrong-commit"),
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
                track(project / "one/a.py")
        case "untracked":
            _ = (project / "one/other.py").touch()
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


@pytest.mark.parametrize(
    "listing",
    FrozenList("h one/a.py", "S one/a.py", "H a.py\ns hidden.py"),
)
def test_assume_unchanged_and_skip_worktree_hide_files_from_status(
    listing: str,
) -> None:
    assert hidden_from_status(listing)
    assert not hidden_from_status("H staged.txt\nH one/a.py\n")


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
    repo = pygit2.Repository(project)
    unplanned = OutcomePlan(commit=Revision(commit), keys=FrozenList())
    assert not value(plan_is_attested(repo, unplanned) > run)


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
    repo = pygit2.init_repository(origin, bare=True)
    source_remote = repo.remotes.create("source", str(source))
    _ = source_remote.fetch()
    _ = repo.references.create("refs/heads/main", commit)
    signer = pygit2.Signature("fixture", "fixture@localhost")
    _ = repo.create_note("fixture", signer, signer, commit, RUN_NOTES)
    fresh = pygit2.init_repository(project)
    remote = fresh.remotes.create("origin", origin)
    _ = remote.fetch()
    fresh.reset(commit, ResetMode.HARD)
    assert RUN_NOTES not in fresh.references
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
    assert (
        fresh.lookup_reference(RUN_NOTES).target
        == repo.lookup_reference(RUN_NOTES).target
    )


def test_every_part_with_an_invalid_check_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    invalid = 'checks = ["missing"]\n'
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PARTS.replace(
                'path = "one"\n', f'path = "one"\n{invalid}'
            )
            + invalid,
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
    assert "one: the part names the check missing" in actual.err
    assert "two: the part names the check missing" in actual.err
    assert summaries(actual.err) == FrozenList(
        "checks outcome-plan: could not plan one",
        "checks outcome-plan: could not plan two",
    )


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
    _ = pygit2.Repository(tmp_path).remotes.create("origin", origin)
    given = shell(tmp_path, known=LANGUAGES, environment=GIT)
    assert commanded(given, given=("outcome-plan", commit)) == INVALID
    captured = capsys.readouterr()
    assert not captured.out
    assert "could not load run notes" in captured.err


def fixture_checks(*checks: Check) -> OrderedMapping[str, Loader]:
    return FrozenOrderedDict.of({
        "python": partial(
            loadable, FakeLanguage(declared=FrozenList.of(checks))
        ),
    })


def run_mutation(_: Context) -> CheckWork:
    return settled(Ok(Verdict(status=Passed())))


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
    [done] = check_lines(capsys.readouterr().out)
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
        commit=Revision(commit), keys=FrozenList()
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
    trim = amend(TRIM, to(Check, units=Units(grain=PerFile())))
    given = shell(
        project,
        profile=controlled("checks.toml"),
        known=fixture_checks(trim),
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("outcome-plan", before)) == 0
    prior = decode_json(capsys.readouterr().out, schema=OutcomePlan)
    (project / "removed.py").unlink()
    after = committed(
        project,
        files=FrozenOrderedDict.of({"edited.py": "EDITED = 3\n"}),
    )
    assert commanded(given, given=("outcome-plan", after)) == 0
    current = decode_json(capsys.readouterr().out, schema=OutcomePlan)
    assert (len(prior.keys), len(current.keys)) == (3, 2)
    assert (
        len(FrozenOrderedSet.of(prior.keys) & FrozenOrderedSet.of(current.keys))
        == 1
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
    given = amend(
        initial,
        to(
            Shell,
            home=home,
        ),
    )
    assert commanded(given, given=("verify",)) == 1
    before = FrozenOrderedDict.of_pairs(
        (unit.check, unit.key) for unit in check_lines(capsys.readouterr().out)
    )
    lock = files.get("uv.lock", "").replace(
        'name = "import-linter"\nversion = "2.17"',
        'name = "import-linter"\nversion = "2.18"',
    )
    write(home, files=FrozenOrderedDict.of({"uv.lock": lock}))
    assert commanded(given, given=("verify",)) == 1
    after = FrozenOrderedDict.of_pairs(
        (unit.check, unit.key) for unit in check_lines(capsys.readouterr().out)
    )
    assert before.get("imports")
    assert after.get("imports")
    assert before.get("imports") != after.get("imports")
    assert before.get("lint")
    assert before.get("lint") == after.get("lint")


def test_outcome_plan_says_why_no_unit_can_share_a_pass(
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
        known=LANGUAGES,
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("outcome-plan", commit)) == 0
    captured = capsys.readouterr()
    actual = decode_json(captured.out, schema=OutcomePlan)
    assert actual.keys == FrozenList()
    assert summaries(captured.err) == FrozenList(
        (
            "checks outcome-plan: one: 0 of 1 units reusable;"
            " fresh execution: 1 no execution profile"
        ),
        (
            "checks outcome-plan: two: 0 of 1 units reusable;"
            " fresh execution: 1 no execution profile"
        ),
    )


def test_outcome_plan_names_the_root_part_with_a_dot(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            "a.py": "VALUE = 1\n",
        }),
    )
    given = shell(
        project,
        known=LANGUAGES,
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("outcome-plan", commit)) == 0
    assert summaries(capsys.readouterr().err) == FrozenList(
        (
            "checks outcome-plan: .: 0 of 1 units reusable;"
            " fresh execution: 1 no execution profile"
        ),
    )


RECIPE: Final = "pinned-tools.toml"
WITH_RECIPE: Final = FrozenOrderedDict.of({
    "python": partial(
        loadable,
        FakeLanguage(
            declared=FrozenList(amend(TRIM, to(Check, recipe=RECIPE)))
        ),
    ),
})


def recipe_summaries(
    project: Path,
    *,
    capsys: pytest.CaptureFixture[str],
    cache: Path,
) -> OrderedSequence[str]:
    given = shell(project, known=WITH_RECIPE, environment=GIT | cache_at(cache))
    commit = str(pygit2.Repository(project).head.target)
    assert commanded(given, given=("outcome-plan", commit)) == 0
    return summaries(capsys.readouterr().err)


def test_a_check_with_a_tracked_recipe_can_share_its_pass(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            RECIPE: "tool = 1\n",
            "a.py": "VALUE = 1\n",
        }),
    )
    actual = recipe_summaries(project, capsys=capsys, cache=tmp_path / "cache")
    assert actual == FrozenList("checks outcome-plan: .: 1 of 1 units reusable")


SEALED: Final = FrozenOrderedDict.of({
    "python": partial(
        loadable,
        FakeLanguage(
            declared=FrozenList(amend(TRIM, to(Check, launches=Launches.NONE)))
        ),
    ),
})


def test_a_check_that_launches_nothing_can_share_its_pass(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    commit = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": ROOT_PART,
            "a.py": "VALUE = 1\n",
        }),
    )
    given = shell(
        project,
        known=SEALED,
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("outcome-plan", commit)) == 0
    assert summaries(capsys.readouterr().err) == FrozenList(
        "checks outcome-plan: .: 1 of 1 units reusable"
    )


def calm(_: Context) -> CheckWork:
    return settled(Ok(Verdict(status=Passed())))


CALM: Final = FrozenOrderedDict.of({
    "python": partial(
        loadable,
        FakeLanguage(
            declared=FrozenList(
                Check(
                    name="calm",
                    run=Whole(run=calm),
                    checkers=FrozenList(),
                    launches=Launches.NONE,
                )
            )
        ),
    ),
})


def test_a_declared_check_runs_while_checks_toml_is_untracked(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _ = committed(project, files=FrozenOrderedDict.of({"a.py": "VALUE = 1\n"}))
    write(project, files=FrozenOrderedDict.of({"checks.toml": ROOT_PART}))
    given = shell(
        project,
        known=CALM,
        environment=GIT | cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("run",)) == 0
    assert [line.status for line in check_lines(capsys.readouterr().out)] == [
        "passed"
    ]
