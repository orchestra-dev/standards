from functools import partial
from pathlib import Path, PurePosixPath
from sys import executable
from typing import Final

import pygit2
import pytest
from checks.cli import commanded
from checks.plan.declaration import Check, Command, Finished, Invocation
from checks.plan.stream import CheckLine
from checks.plan.units import PerPart, Units
from librarian.core.keys import Key
from librarian.core.outcomes import Observed
from librarian.shell.outcome_plan import OutcomePlan
from librarian.shell.results import outcomes_at
from standards_testkit.helpers import GIT, decode_json
from standards_testkit.runner import FakeLanguage, controlled, loadable
from standards_testkit.shells import (
    PINNED,
    cache_at,
    committed,
    faked,
    shell,
)
from standards_testkit.worktrees import commit_index
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, to
lazy from checks.plan.host import Shell
lazy from std.collections import OrderedMapping, OrderedSequence

SCOPE: Final = "LIBRARIAN_OUTCOME_SCOPE"
MAIN: Final = "refs/notes/librarian-outcomes-main"
PARTS: Final = (
    '[[part]]\nlanguage = "python"\npath = "."\n'
    '[[part]]\nlanguage = "python"\npath = "extra"\n'
)
PART_COUNT: Final = 2
REFUSED: Final = 2
REJECTED: Final = b"fixture-credential"
CHECKS: Final = FrozenList(
    Check(
        name=name,
        run=Command(argv=FrozenList((program,))),
        checkers=FrozenList(),
    )
    for name, program in (("quick", "passing"), ("slow", "failing"))
)
KNOWN: Final = FrozenOrderedDict.of({
    "python": partial(loadable, FakeLanguage(declared=CHECKS)),
})


def fixture_at(folder: Path, *, starting: str) -> tuple[Path, str]:
    project = folder / "project"
    revision = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PARTS,
            "app.py": "VALUE = 1\n",
            "extra/other.py": "VALUE = 2\n",
            "source.txt": "before\n",
            "extra/other.txt": "extra\n",
        }),
    )
    origin = folder / "origin.git"
    repo = pygit2.Repository(project)
    _ = repo.remotes.create("origin", str(origin))
    if starting != "offline":
        bare = pygit2.init_repository(origin, bare=True)
        source = bare.remotes.create("source", str(project))
        _ = source.fetch()
        _ = bare.references.create(MAIN, revision)
        if starting == "main":
            _ = bare.references.create("refs/heads/main", revision)
    if starting == "dirty":
        _ = (project / "source.txt").write_text("dirty\n", encoding="utf-8")
    return project, revision


def checks_at(project: Path, *, starting: str, scope: str) -> Shell:
    def invoke(invocation: Invocation) -> Finished:
        match invocation.argv:
            case (
                program,
                "-I",
                "-m",
                "librarian",
                "notes",
                "publish",
                path,
                *destination,
            ) if program == executable:
                with (project.parent / "published.json").open("xb") as output:
                    _ = output.write(Path(path).read_bytes())
                _ = (project.parent / "destination").write_text(
                    " ".join(destination)
                )
                if starting == "rejected":
                    return Finished(status=1, stderr=REJECTED)
                return Finished(status=0)
            case ("passing",):
                if starting == "head changed":
                    _ = commit_index(project)
                return Finished(status=0)
            case ("failing",):
                if starting == "dirty":
                    _ = (project / "source.txt").write_text(
                        "before\n", encoding="utf-8"
                    )
                if starting == "dirtied":
                    _ = (project / "source.txt").write_text(
                        "after\n", encoding="utf-8"
                    )
                return Finished(status=int(starting == "clean"))
            case _:
                return PINNED(invocation)

    return shell(
        project,
        tools=faked(invoke),
        profile=controlled("checks.toml"),
        known=KNOWN,
        environment=GIT
        | cache_at(project.parent / "cache")
        | FrozenOrderedDict.of({SCOPE: scope}),
    )


@pytest.mark.parametrize(
    ("starting", "scope", "destination", "status"),
    FrozenList((
        ("clean", "pr/27", "--pr 27", 1),
        ("passing checks", "main", "", 0),
    )),
)
def test_a_scoped_run_publishes_its_complete_revision_plan(
    tmp_path: Path,
    starting: str,
    scope: str,
    destination: str,
    status: int,
) -> None:
    project, commit = fixture_at(tmp_path, starting=starting)
    given = checks_at(project, starting=starting, scope=scope)
    assert commanded(given, given=("run", ".")) == status
    text = (tmp_path / "published.json").read_text(encoding="utf-8")
    plan = decode_json(text, schema=OutcomePlan)
    assert plan.commit == commit
    assert plan.version == 1
    assert len(plan.keys) == len(CHECKS) * PART_COUNT
    assert (tmp_path / "destination").read_text(encoding="utf-8") == destination


def staged_here(project: Path) -> OrderedSequence[str]:
    return FrozenList(
        name
        for name in pygit2.Repository(project).references
        if name.startswith("refs/worktree/librarian/outcomes/")
    )


def references(origin: Path) -> OrderedMapping[str, str]:
    repo = pygit2.Repository(origin)
    return FrozenOrderedDict(
        (name, str(repo.lookup_reference(name).target))
        for name in sorted(repo.references)
    )


@pytest.mark.parametrize("starting", FrozenList(("head changed", "offline")))
def test_ineligible_runs_keep_observations_in_their_original_revision(
    tmp_path: Path,
    starting: str,
) -> None:
    project, commit = fixture_at(tmp_path, starting=starting)
    given = checks_at(project, starting=starting, scope="pr/27")
    _ = commanded(given, given=("run", "."))
    assert not (tmp_path / "published.json").exists()
    local = FrozenList(ref for ref in staged_here(project) if "/local/" in ref)
    assert local == FrozenList((
        f"refs/worktree/librarian/outcomes/pr/27/local/{commit}",
    ))


@pytest.mark.parametrize("starting", FrozenList(("dirty", "dirtied")))
def test_changes_to_both_checks_leave_no_observations(
    tmp_path: Path,
    starting: str,
) -> None:
    project, _ = fixture_at(tmp_path, starting=starting)
    given = checks_at(project, starting=starting, scope="pr/27")
    assert commanded(given, given=("run", ".")) == REFUSED
    assert not (tmp_path / "published.json").exists()
    assert all("/local/" not in name for name in staged_here(project))


def independently_scoped(given: Shell) -> Shell:
    quick, slow = CHECKS
    inputs = PerPart(reads=FrozenList((PurePosixPath("app.py"),)))
    isolated = amend(quick, to(Check, units=Units(grain=inputs)))
    fake = FakeLanguage(declared=FrozenList((isolated, slow)))
    return amend(
        given,
        to(
            Shell,
            languages=FrozenOrderedDict.of({"python": partial(loadable, fake)}),
        ),
    )


@pytest.mark.parametrize("starting", FrozenList(("dirty", "dirtied")))
def test_only_the_unaffected_observation_stays_local_after_an_edit(
    tmp_path: Path,
    starting: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, commit = fixture_at(tmp_path, starting=starting)
    given = checks_at(project, starting=starting, scope="pr/27")
    scoped = independently_scoped(given)
    assert commanded(scoped, given=("run", ".")) == REFUSED
    assert not (tmp_path / "published.json").exists()
    assert (
        f"refs/worktree/librarian/outcomes/pr/27/local/{commit}"
        in staged_here(project)
    )
    first, second, _ = capsys.readouterr().out.splitlines()
    quick = decode_json(first, schema=CheckLine)
    slow = decode_json(second, schema=CheckLine)
    assert quick.check == "quick"
    assert quick.key is not None
    assert slow.check == "slow"
    assert slow.key is not None
    store = outcomes_at(
        pygit2.Repository(project), environment=given.environment
    )
    observations = store.noted((Key(quick.key), Key(slow.key)))
    assert isinstance(observations.get(Key(quick.key)), Observed)
    assert observations.get(Key(slow.key)) is None


def test_verify_does_not_stage_or_publish_scoped_outcomes(
    tmp_path: Path,
) -> None:
    project, _ = fixture_at(tmp_path, starting="clean")
    given = checks_at(project, starting="clean", scope="pr/27")
    _ = commanded(given, given=("verify",))
    assert not (tmp_path / "published.json").exists()
    assert all("/local/" not in name for name in staged_here(project))


@pytest.mark.parametrize("origin_state", FrozenList(("main", "unmatched")))
def test_unscoped_verify_reads_bounded_main_without_the_legacy_ref(
    tmp_path: Path,
    origin_state: str,
) -> None:
    project, _ = fixture_at(tmp_path, starting=origin_state)
    origin = tmp_path / "origin.git"
    before = references(origin)
    given = checks_at(project, starting="passing checks", scope="")
    _ = commanded(given, given=("verify",))
    assert staged_here(project) == FrozenList((
        "refs/worktree/librarian/outcomes/main/source/0",
    ))
    assert not (tmp_path / "published.json").exists()
    assert before == references(origin)


@pytest.mark.parametrize(
    "origin_state", FrozenList(("main", "unmatched", "offline"))
)
def test_unscoped_runs_never_push_legacy_outcomes_to_a_bounded_origin(
    tmp_path: Path,
    origin_state: str,
) -> None:
    project, commit = fixture_at(tmp_path, starting=origin_state)
    given = checks_at(project, starting="passing checks", scope="")
    assert commanded(given, given=("run", ".")) == 0
    assert (tmp_path / "published.json").exists() == (origin_state == "main")
    assert (
        f"refs/worktree/librarian/outcomes/main/local/{commit}"
        in staged_here(project)
    )
    if origin_state == "offline":
        return
    assert "refs/notes/librarian-outcomes" not in references(
        tmp_path / "origin.git"
    )


def test_invalid_scope_is_reported_through_the_command(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, _ = fixture_at(tmp_path, starting="clean")
    given = checks_at(project, starting="clean", scope="pr/invalid")
    assert commanded(given, given=("run",)) == REFUSED
    assert f"checks run: {SCOPE} must be" in capsys.readouterr().err
    assert not (tmp_path / "published.json").exists()
    assert all("/local/" not in name for name in staged_here(project))


def test_refused_publication_reports_failure_without_child_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, _ = fixture_at(tmp_path, starting="rejected")
    given = checks_at(project, starting="rejected", scope="pr/27")
    assert commanded(given, given=("run", ".")) == REFUSED
    diagnostic = capsys.readouterr().err
    assert "librarian notes publish failed" in diagnostic
    assert REJECTED.decode() not in diagnostic
