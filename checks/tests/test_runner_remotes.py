from dataclasses import replace
from pathlib import Path

import pygit2
from standards_testkit.fakes import Spy, check
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import GIT
from standards_testkit.runner import (
    FakeLanguage,
    fake_tools,
    host,
    recorded,
    recorded_in,
    run_fake,
    started,
    synced_run,
    told,
    write,
)
from std.collections import FrozenList

from checks.runtime.runner import UNFETCHED, UNSTORED, Remote, synced
from tests.runner_data import FAIL, PLAN
lazy from checks.plan.host import NoteFailure


def cloned(work: Path) -> Path:
    clone = work / "clone"
    _ = pygit2.init_repository(str(clone))
    write(clone / "app.py", text="VALUE = 1\n")
    write(clone / "a/lib.py", text="A = 1\n")
    write(clone / "b/lib.py", text="B = 1\n")
    repo = pygit2.Repository(clone)
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    return clone


def test_unscoped_runs_keep_their_passes_local(work: Path) -> None:
    _ = pygit2.init_repository(str(work / "origin.git"), bare=True)
    repo = pygit2.Repository(work / "project")
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    found = run_fake(work, fake=(check("lint"),))
    assert not found.stderr
    assert not recorded_in(work / "origin.git")
    assert recorded(work) == ("passed",)
    fake = FakeLanguage(declared=FrozenList((check("lint"),)))
    there = replace(started(work, fake=fake), project=cloned(work))
    assert synced_run(there, kept=host(work)) == 0
    assert FrozenList(told(work, status=0).statuses()) == (
        ("lint", ".", "passed"),
    )


def test_a_verify_holds_the_runs_of_origin_before_it_keys(
    work: Path,
) -> None:
    _ = pygit2.init_repository(str(work / "origin.git"), bare=True)
    repo = pygit2.Repository(work / "project")
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    signer = pygit2.Signature("test", "test@localhost")
    about = str(repo.create_blob("recorded"))
    ref = "refs/notes/librarian-runs"
    _ = repo.create_note("recorded", signer, signer, about, ref)
    assert run_fake(work, fake=(check("lint"),)).status == 0
    checkout = cloned(work)
    second = pygit2.Repository(checkout)
    held = Spy[str]()

    def keyed(*, unfetched: NoteFailure | None) -> int:
        held.record(second.lookup_note(about, ref).message)
        return 1 if unfetched is not None else 0

    remote = Remote(
        folder=work / "clone",
        mode="verify",
        environment=GIT,
        tools=fake_tools(work / "logs"),
        tell=held.record,
    )
    assert synced(remote, launch=keyed) == 0
    assert held.seen() == ("recorded",)


def test_passes_that_cannot_be_pushed_fail_the_run_and_are_named(
    work: Path,
) -> None:
    repo = pygit2.Repository(work / "project")
    _ = repo.remotes.create("origin", str(work / "missing.git"))
    found = run_fake(work, fake=(check("lint"),))
    assert found.status == 2
    assert found.stderr.startswith("librarian notes sync failed: ")
    assert f"\n{UNSTORED}: librarian notes sync failed: " in found.stderr
    assert recorded(work) == ("passed",)


def test_a_failed_unscoped_run_keeps_prior_passes_local(work: Path) -> None:
    first = run_fake(work, fake=(check("lint"),))
    assert first.status == 0
    _ = pygit2.init_repository(str(work / "origin.git"), bare=True)
    repo = pygit2.Repository(work / "project")
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    found = run_fake(work, fake=(check("lint"), check("format", command=FAIL)))
    assert found.status == 1
    assert not found.stderr
    assert not recorded_in(work / "origin.git")
    assert recorded(work) == ("passed",)


def test_verify_needs_recorded_passes_it_can_fetch_and_read(work: Path) -> None:
    assert_lines_name_the_fix((UNFETCHED,))
    repo = pygit2.Repository(work / "project")
    _ = repo.remotes.create("origin", str(work / "missing.git"))
    unfetched = run_fake(work, fake=(), selection=PLAN)
    assert unfetched.status == 2
    assert unfetched.stderr.startswith("librarian notes sync failed: ")
    assert unfetched.stderr.endswith(f"\n{UNFETCHED}\n")
    _ = pygit2.init_repository(str(work / "missing.git"), bare=True)
    fetched = run_fake(work, fake=(), selection=PLAN)
    assert (fetched.status, fetched.stderr) == (0, "")
