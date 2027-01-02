from enum import Enum, auto
from functools import partial
from os import pathsep
from pathlib import Path, PurePosixPath
from typing import Final, Never
lazy from collections.abc import Iterator

import pygit2
import pytest
import std.files
from librarian.core.hermetic import (
    EnvironmentFailed,
    Scratch,
    TreeRun,
    tree_run,
)
from librarian.core.keys import GraphChanged
from librarian.core.verification import ScopeName
from standards_testkit import shells
from standards_testkit.fakes import ABSENT, PASS, Spy, check
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import PINS, entry
from standards_testkit.runner import (
    FakeLanguage,
    appended,
    batch,
    calls,
    copied,
    fake_tools,
    host,
    read,
    read_check,
    recorded,
    run_fake,
    started,
    synced_run,
    told,
    write,
)
from standards_testkit.worktrees import commit_index
from std import blocking, runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, Scope, Steps, do, settled
from std.files import temp_directory
from std.record import amend, record, to
from std.result import Err, Ok, Result, raised, value
from std.schema import Malformed

from checks.base.exceptions import EXCEPTIONS
from checks.base.modules import module_name
from checks.base.sides import Files
from checks.base.values import (
    Failed,
    Finding,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
)
from checks.plan.declaration import (
    Check,
    Checker,
    CheckOptions,
    Command,
    Definition,
    Finished,
    Invocation,
    Launches,
    PerDefinition,
    ProgramLookup,
    Tools,
    Whole,
    Workspace,
)
from checks.plan.package import Package, Run
from checks.plan.results import Logged
from checks.plan.selection import Selection
from checks.plan.stream import CheckLine, Indexing, RunResult
from checks.plan.units import Matching, PerFile, PerMutant, PerRule, Units
from checks.runtime import runner
from checks.runtime.runner import (
    Host,
    Session,
    run,
    unkept,
    unverifiable,
)
from tests.runner_data import (
    FAIL,
    LIB,
    MUTATE,
    PLAN,
    is_lib_py,
    reported_sync,
    unstaged,
)
lazy from checks.plan.declaration import Context
lazy from checks.plan.selection import Mode
lazy from checks.plan.tools import Tool

EDIT: Final = Command(argv=FrozenList("edit", "app.py"))


COMMAND_CHECK: Final = """\
[[check]]
name = "scrub"
command = ["scrub", "--check", "--at=$NODE"]
tools = ["NODE"]
"""


def watched(work: Path) -> tuple[Tools, Spy[Invocation]]:
    tools = fake_tools(work / "logs")
    seen = Spy[Invocation]()

    def keeping(given: Invocation) -> Effect[Finished]:
        seen.record(given)
        return tools.run(given)

    return Tools(run=keeping, locate=tools.locate), seen


def test_a_run_writes_a_result_for_each_check_and_one_for_the_run(
    work: Path,
) -> None:
    found = run_fake(work, fake=(check("format"), check("lint", command=FAIL)))
    [passing] = found.of("format")
    [failing] = found.of("lint")
    assert FrozenList.of(found.statuses()) == (
        ("format", ".", "passed"),
        ("lint", ".", "failed"),
    )
    assert passing == CheckLine(
        language="python",
        kind="check",
        check="format",
        scope=ScopeName("."),
        key=passing.key,
        status="passed",
        reason=None,
        logged=Logged(log=str(work / "logs/format.log")),
        findings=FrozenList(),
    )
    assert failing.logged is not None
    assert failing.logged.log == str(work / "logs/lint.log")
    assert failing.key != passing.key
    assert found.run == RunResult(
        status="failed",
        errors=FrozenList(),
        logs=str(work / "logs"),
        indexing=Indexing(refreshes=2),
    )
    assert found.status == 1
    assert not found.stderr
    assert recorded(work) == ("passed",)


@do
def deferred(context: Context) -> Steps[Verdict, Never, Scope]:
    scratch = yield from temp_directory(inside=context.logs).merged()
    assert isinstance(scratch, Path)
    assert scratch.is_dir()
    observed = context.logs / "observed"
    saved = yield from (f"{scratch}\n" >> std.files.Log(observed)).merged()
    assert saved == f"{scratch}\n"
    return Verdict(status=Passed())


def test_a_check_runs_its_effect_once_and_releases_its_scope(
    work: Path,
) -> None:
    lint = Check(name="lint", run=Whole(run=deferred), checkers=FrozenList())
    [first] = run_fake(work, fake=(lint,)).checks
    assert first.status == "passed"
    [scratch] = read(work / "logs/observed").splitlines()
    assert not Path(scratch).exists()
    [again] = run_fake(work, fake=(lint,)).checks
    assert again.status == "recorded"
    assert read(work / "logs/observed") == f"{scratch}\n"


@do
def tracked_lease(
    checking: runner.OnTree,
    /,
    *,
    tree: TreeRun | EnvironmentFailed,
    work: Path,
) -> Steps[Verdict, OSError | Malformed, Scope]:
    _ = yield from b"ready" >> std.files.File(work / "acquired")
    verdict = yield from checking(tree)
    _ = yield from b"closed" >> std.files.File(work / "released")
    return verdict


@pytest.mark.parametrize(
    "failure",
    FrozenList(None, EnvironmentFailed(command=FrozenList("uv", "sync"))),
)
def test_a_tree_lease_surrounds_the_running_check(
    work: Path,
    failure: EnvironmentFailed | None,
) -> None:
    folder = PurePosixPath(work)
    acquired = work / "acquired"
    released = work / "released"
    tree = failure or tree_run(
        folder,
        venv=folder / "venv",
        scratch=Scratch.within(folder / "scratch"),
        plugins=None,
    )

    @do
    def inspected(context: Context) -> Steps[Verdict, Never]:
        assert context.test_tree is tree
        assert not released.exists()
        found = yield from (acquired >> std.files.read).merged()
        assert found == b"ready"
        return Verdict(status=Failed() if failure else Passed())

    attempt = runner.Attempt(
        context=shells.context(work / "project"),
        lend_tree=partial(tracked_lease, tree=tree, work=work),
    )
    assert not acquired.exists()
    assert not released.exists()
    result = value(attempt.perform(inspected) > runtime.run)
    expected = Failed if failure else Passed
    assert isinstance(result.status, expected)
    assert released.read_bytes() == b"closed"


def test_a_tree_acquisition_error_fails_before_running_the_check(
    work: Path,
) -> None:
    missing = Err(OSError("missing tree root"))

    def refused(
        _checking: runner.OnTree,
        /,
    ) -> Effect[Verdict, OSError | Malformed, Scope]:
        return settled(missing)

    attempt = runner.Attempt(
        context=shells.context(work / "project"), lend_tree=refused
    )
    failed = value(attempt.perform(deferred) > runtime.run)
    assert failed.status == Failed(reason=Reason(text="missing tree root"))
    assert not (work / "logs/observed").exists()


def test_a_check_step_waits_for_the_runner(
    tmp_path: Path,
) -> None:
    observed = tmp_path / "selected"

    def record_selection(
        given: Context,
        *,
        selected: OrderedSequence[str],
    ) -> Verdict:
        _ = (given.logs / "selected").write_text(",".join(selected) + "\n")
        return Verdict(status=Passed(), passed=FrozenOrderedSet.of(selected))

    step = blocking.step(record_selection)
    inputs = FrozenList("app.py", "helper.py")
    pending = step(shells.context(tmp_path, logs=tmp_path), selected=inputs)
    assert not observed.exists()
    assert value(pending > runtime.run) == Verdict(
        status=Passed(), passed=FrozenOrderedSet.of(inputs)
    )
    assert read(observed) == "app.py,helper.py\n"


def test_a_recorded_pass_is_not_run_again(work: Path) -> None:
    [first] = run_fake(work, fake=(check("lint"),)).checks
    assert calls(work) == ("pass",)
    again = run_fake(work, fake=(check("lint"),))
    assert again.checks == (
        amend(first, to(CheckLine, status="recorded", logged=None)),
    )
    assert (again.status, again.run.status) == (0, "passed")
    assert not calls(work)


class StandardsCheckout(Enum):
    SIBLING = auto()
    NESTED = auto()
    LINKED_WORKTREE = auto()


def with_standards_check(work: Path, *, home: Path) -> Run:
    checker = Checker(module=module_name("standards"), qualname="lint")
    lint = Check(name="lint", run=PASS, checkers=FrozenList(checker))
    fake = FakeLanguage(declared=FrozenList(lint))
    return amend(
        started(work, fake=fake),
        to(
            Run,
            home=home,
        ),
    )


@pytest.mark.parametrize("checkout", StandardsCheckout)
def test_an_external_standards_check_uses_its_checkout_head(
    work: Path,
    checkout: StandardsCheckout,
) -> None:
    source = work / "home"
    home = (
        source
        if checkout is StandardsCheckout.SIBLING
        else work / "project/.standards"
    )
    _ = commit_index(source)
    if checkout is StandardsCheckout.LINKED_WORKTREE:
        repo = pygit2.Repository(source)
        _ = repo.add_worktree("linked", str(home))
        linked = pygit2.Repository(home)
        linked.set_head(linked.revparse_single("HEAD").id)
        assert linked.head_is_detached
        assert (home / ".git").is_file()
    elif checkout is StandardsCheckout.NESTED:
        _ = copied(source, to=home)
    begun = with_standards_check(work, home=home)

    ran = reported_sync(work, begun=begun)
    assert ran.status == 0, ran.run.errors
    [first] = ran.of("lint")
    _ = commit_index(home)
    [next_head] = reported_sync(work, begun=begun).of("lint")
    assert next_head.status == "passed"
    assert next_head.key != first.key


def test_standards_in_a_project_subfolder_looks_up_the_checker_in_the_project(
    work: Path,
) -> None:
    home = work / "project/standards"
    home.mkdir()
    begun = with_standards_check(work, home=home)
    found = reported_sync(work, begun=begun)
    [error] = found.run.errors
    assert "standards.lint names no function in the checkout" in error


def profile_key(work: Path, *, option: str, profile: str) -> str:
    path = work / "project" / profile
    write(path, text="threshold = 7\n")
    command = Command(argv=FrozenList("pass", option, str(path)))
    lint = amend(
        check("lint", command=command),
        to(
            Check,
            shipped=FrozenList(str(path)),
        ),
    )
    found = run_fake(work, fake=(lint,))
    assert found.status == 0
    [result] = found.checks
    assert result.key is not None
    return result.key


def test_a_shipped_argument_follows_the_checkout_without_losing_its_identity(
    tmp_path: Path,
    template: Path,
) -> None:
    def key(
        name: str,
        *,
        option: str = "--config",
        profile: str = "one/rule.toml",
    ) -> str:
        return profile_key(
            copied(template, to=tmp_path / name), option=option, profile=profile
        )

    first = key("checkout")
    assert key("replay") == first
    assert key("option", option="--alternate") != first
    assert key("moved", profile="two/rule.toml") != first


def test_a_shipped_profile_tracks_mode_and_dirty_content(work: Path) -> None:
    project = work / "project"
    profile = project / "profile.toml"
    write(profile, text="threshold = 7\n")
    path = str(profile)
    lint = amend(
        check("lint"),
        to(
            Check,
            shipped=FrozenList(path),
            units=Units(grain=PerFile()),
        ),
    )
    recorded_run = run_fake(work, fake=(lint,))
    assert recorded_run.status == 0
    verify = Selection(mode="verify")
    assert run_fake(work, fake=(lint,), selection=verify).status == 0

    profile.chmod(0o755)
    assert run_fake(work, fake=(lint,), selection=verify).status == 1
    profile.chmod(0o644)
    assert run_fake(work, fake=(lint,), selection=verify).status == 0

    unstaged(profile, text="threshold = 8\n")
    assert run_fake(work, fake=(lint,), selection=verify).status == 1
    profile.unlink()
    assert run_fake(work, fake=(lint,), selection=verify).status == 1


def test_an_external_shipped_file_tracks_replacement(work: Path) -> None:
    rule_file = work / "home" / "rule.yml"
    write(rule_file, text="id: my-lint\n")
    lint = amend(check("lint"), to(Check, shipped=FrozenList(str(rule_file))))
    assert run_fake(work, fake=(lint,)).status == 0
    verify = Selection(mode="verify")
    assert run_fake(work, fake=(lint,), selection=verify).status == 0

    write(rule_file, text="id: my-other-lint\n")
    assert run_fake(work, fake=(lint,), selection=verify).status == 1
    rule_file.unlink()
    assert run_fake(work, fake=(lint,), selection=verify).status == 1


def test_a_command_runs_in_its_folder_with_its_environment(work: Path) -> None:
    command = Command(
        argv=FrozenList("pass", "--quiet"),
        env=FrozenOrderedDict.of({"EXTRA": "more", "LANG": "C"}),
        cwd="a",
    )
    fake = FakeLanguage(declared=FrozenList(check("lint", command=command)))
    begun = started(
        work,
        fake=fake,
        environment=FrozenOrderedDict.of({"HOME": "/home/me", "LANG": "sv"}),
    )
    tools, seen = watched(work)
    status = run(amend(begun, to(Run, tools=tools)), host=host(work))
    assert status == 0
    [given] = seen.seen()
    assert given.argv == ("pass", "--quiet")
    assert given.cwd == str(work / "project/a")
    assert given.env == FrozenOrderedDict.of({
        "PATH": "/usr/bin",
        "XDG_CACHE_HOME": str(work / "cache"),
        "HOME": "/home/me",
        "LANG": "C",
        "EXTRA": "more",
    })
    assert read(work / "logs/lint.log") == "pass --quiet\n/usr/bin\nmore\n"


def test_a_file_changed_during_the_run_leaves_every_unit_it_reads_unrecorded(
    work: Path,
) -> None:
    found = run_fake(work, fake=(check("lint", command=EDIT), check("format")))
    [lint] = found.of("lint")
    assert FrozenList.of(found.statuses()) == (
        ("lint", ".", "passed"),
        ("format", ".", "passed"),
    )
    assert not recorded(work)
    verified = run_fake(
        work,
        fake=(check("lint", command=EDIT), check("format")),
        selection=Selection(mode="verify"),
    )
    assert FrozenList.of(verified.statuses()) == (
        ("lint", ".", "unproven"),
        ("format", ".", "unproven"),
    )
    [unproven] = verified.of("lint")
    assert unproven.key not in {lint.key, None}
    assert (verified.status, verified.run.status) == (1, "failed")
    assert calls(work) == ("edit", "pass")


@blocking.step
def editing(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    assert FrozenList.of(selected) == ("a", "b")
    appended("# edited\n", path=context.project / "a/lib.py")
    return Verdict(status=Passed())


def test_a_step_is_handed_the_members_and_an_edit_leaves_it_unrecorded(
    work: Path,
) -> None:
    fake = FakeLanguage(
        declared=FrozenList(batch("lint", step=editing)),
        folders=FrozenList("a", "b"),
    )
    found = run_fake(work, fake=fake)
    assert FrozenList.of(found.statuses()) == (("lint", ".", "passed"),)
    assert not recorded(work)
    assert found.status == 2
    assert any("plan changed" in error for error in found.run.errors)


@blocking.step
def flaky(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    assert not selected
    assert context.snapshot is not None
    return Verdict(status=Flaky())


def test_a_test_that_passed_on_its_retry_is_flaky_and_recorded(
    work: Path,
) -> None:
    tests = Check(name="test", run=flaky, checkers=FrozenList())
    found = run_fake(work, fake=(tests,))
    [result] = found.checks
    assert result.status == "flaky"
    assert result.logged == Logged(log=str(work / "logs/test.log"))
    assert (found.status, found.run.status) == (0, "passed")
    assert recorded(work) == ("passed",)


def test_a_missing_tool_fails_the_check(work: Path) -> None:
    lint = check("lint", command=Command(argv=FrozenList(ABSENT, "check")))
    found = run_fake(work, fake=(lint,))
    [failed] = found.checks
    assert (failed.status, failed.reason) == (
        "failed",
        Reason(text=f"{ABSENT} not installed", fix=f"install {ABSENT}"),
    )
    assert failed.logged is None
    assert failed.key is not None
    assert (found.status, found.run.status) == (1, "failed")
    assert not recorded(work)
    assert not calls(work)


@blocking.step
def unable(_: Context) -> Verdict:
    return Verdict(
        status=Skipped(
            reason=Reason(text="requires os.fork", fix="run it on Linux"),
        ),
    )


@blocking.step
def nothing(_: Context) -> Verdict:
    return Verdict(status=Skipped(reason=Reason(text="no sources")))


def test_a_step_that_cannot_run_here_fails_when_it_names_a_fix(
    work: Path,
) -> None:
    checks = (
        Check(name="test", run=Whole(run=unable), checkers=FrozenList()),
        Check(name="unused", run=Whole(run=nothing), checkers=FrozenList()),
    )
    in_ci = run_fake(work, fake=checks)
    assert FrozenList.of(in_ci.statuses()) == (
        ("test", ".", "failed"),
        ("unused", ".", "skipped"),
    )
    assert FrozenList.of(told.logged for told in in_ci.checks) == (None, None)
    assert not recorded(work)


@do
def asking(context: Context) -> Steps[Verdict, Never, Scope]:
    asked = Invocation(
        argv=FrozenList("uv", "workspace", "dir"),
        cwd=str(context.project),
        env=FrozenOrderedDict(),
    )
    done = yield from context.tools.run(asked).merged()
    assert isinstance(done, Finished)
    return Verdict(status=Passed())


@blocking.step
def quiet(_: Context) -> Verdict:
    return Verdict(status=Passed())


@do
def launching(context: Context) -> Steps[Verdict, Never, Scope]:
    asked = Invocation(
        argv=FrozenList("tool"),
        cwd=str(context.project),
        env=context.environment | FrozenOrderedDict.of({"OWN": "1"}),
    )
    _ = yield from context.tools.run(asked).merged()
    return Verdict(status=Passed())


def test_a_check_with_pinned_tools_launches_them_in_a_fixed_environment(
    work: Path,
) -> None:
    def environment_of(
        name: str,
        *,
        launches: Launches,
    ) -> OrderedMapping[str, str]:
        check = Check(
            name=name,
            run=Whole(run=launching),
            checkers=FrozenList(),
            launches=launches,
        )
        begun = started(
            work,
            fake=FakeLanguage(declared=FrozenList(check)),
            environment=FrozenOrderedDict.of({"AMBIENT": "x"}),
        )
        tools, seen = watched(work)
        assert run(amend(begun, to(Run, tools=tools)), host=host(work)) == 0
        [launched] = seen.seen()
        return launched.env

    pinned = environment_of("pinned", launches=Launches.PINNED)
    assert "AMBIENT" not in pinned
    assert pinned.get("OWN") == "1"
    assert pinned.get("PATH") == "/usr/bin"
    opened = environment_of("open", launches=Launches.ANY)
    assert opened.get("AMBIENT") == "x"


def test_a_check_declared_to_launch_nothing_fails_when_it_launches(
    work: Path,
) -> None:
    checks = (
        Check(
            name="loud",
            run=Whole(run=asking),
            checkers=FrozenList(),
            launches=Launches.NONE,
        ),
        Check(
            name="quiet",
            run=Whole(run=quiet),
            checkers=FrozenList(),
            launches=Launches.NONE,
        ),
        Check(name="open", run=Whole(run=asking), checkers=FrozenList()),
    )
    found = run_fake(work, fake=checks)
    assert FrozenList.of(found.statuses()) == (
        ("loud", ".", "failed"),
        ("quiet", ".", "passed"),
        ("open", ".", "passed"),
    )
    [loud, _, _] = found.checks
    assert loud.reason == Reason(
        text=(
            "loud is declared to launch nothing, but it asked for"
            " `uv workspace dir`"
        ),
        fix=None,
    )


def test_a_declared_verdict_is_reported_and_nothing_runs(work: Path) -> None:
    types = Check(
        name="types",
        run=Verdict(status=Skipped(reason=Reason(text="no uv.lock"))),
        checkers=FrozenList(),
    )
    found = run_fake(work, fake=(types,))
    [result] = found.checks
    assert (result.status, result.reason, result.key) == (
        "skipped",
        Reason(text="no uv.lock", fix=None),
        None,
    )
    assert found.status == 0
    assert not (work / "logs/types.log").exists()


def test_only_the_chosen_checks_run(work: Path) -> None:
    checks = (
        check("format"),
        check("lint"),
        Check(name="mutation", run=FAIL, checkers=FrozenList()),
    )
    found = run_fake(
        work,
        fake=checks,
        selection=Selection(checks=FrozenList("lint")),
    )
    assert FrozenList.of(found.statuses()) == (("lint", ".", "passed"),)


def test_an_unknown_check_ends_the_run_as_an_error_before_any_runs(
    work: Path,
) -> None:
    found = run_fake(
        work,
        fake=(check("lint"),),
        selection=Selection(checks=FrozenList("typo")),
    )
    assert not found.checks
    assert (found.status, found.run.status) == (2, "error")
    [error] = found.run.errors
    assert "the part names the check typo" in error
    assert_lines_name_the_fix(found.run.errors)
    assert not calls(work)


def test_a_check_the_run_leaves_out_is_not_keyed(work: Path) -> None:
    mutation = Check(name="mutation", run=FAIL, checkers=FrozenList())
    unpicked = Check(name="types", run=FAIL, checkers=FrozenList())
    found = run_fake(
        work,
        fake=(check("lint"), mutation, unpicked),
        selection=Selection(checks=FrozenList("lint")),
    )
    assert FrozenList.of(found.statuses()) == (("lint", ".", "passed"),)
    assert (found.status, found.run.errors) == (0, ())
    assert len(recorded(work)) == 1


def test_a_declared_check_is_keyed_and_recorded(work: Path) -> None:
    write(work / "project/checks.toml", text=COMMAND_CHECK)
    found = run_fake(work, fake=())
    [scrub] = found.checks
    assert scrub.status == "passed"
    assert recorded(work) == ("passed",)
    assert FrozenList.of(
        run_fake(work, fake=(), selection=Selection()).statuses()
    ) == (("scrub", ".", "recorded"),)


def test_out_of_git_every_check_runs_unkeyed_and_the_run_says_why(
    tmp_path: Path,
) -> None:
    for folder in ("home", "project", "logs"):
        (tmp_path / folder).mkdir()
    found = run_fake(tmp_path, fake=(check("lint"),))
    [result] = found.checks
    assert (result.status, result.key) == ("passed", None)
    assert found.status == 0
    assert found.stderr == unkept(tmp_path / "project")
    verified = run_fake(
        tmp_path,
        fake=(check("lint"),),
        selection=Selection(mode="verify"),
    )
    assert (verified.status, verified.checks) == (2, ())


def keys_at(work: Path, *, home: Path) -> Iterator[str | None]:
    fake = FakeLanguage(declared=FrozenList(check("lint")))
    begun = amend(started(work, fake=fake), to(Run, home=home))
    status = synced_run(begun, kept=host(work))
    return (found.key for found in told(work, status=status).checks)


def test_an_untracked_file_in_the_project_leaves_the_key(work: Path) -> None:
    home = work / "home"
    keys = FrozenList.of(keys_at(work, home=home))
    unstaged(work / "project/.scratch-gate.log", text="first run\n")
    assert FrozenList.of(keys_at(work, home=home)) == keys


def test_an_untracked_exception_leaves_the_key(work: Path) -> None:
    write(work / "project/shared.py", text="def kept() -> None: ...\n")
    tests_lint = Check(
        name="lint",
        run=PASS,
        side="tests",
        checkers=FrozenList(),
    )
    fake = FakeLanguage(declared=FrozenList(tests_lint))
    clean = synced_run(started(work, fake=fake), kept=host(work))
    [before] = told(work, status=clean).checks
    unstaged(
        work / "project/exceptions.toml",
        text=f'{entry("shared.py", rule="unused")}names = ["kept"]\n',
    )
    excepted = synced_run(started(work, fake=fake), kept=host(work))
    [after] = told(work, status=excepted).checks
    assert after.key == before.key


def test_an_untracked_checks_toml_leaves_the_keys(work: Path) -> None:
    home = work / "home"
    keys = FrozenList.of(keys_at(work, home=home))
    unstaged(work / "project/checks.toml", text=COMMAND_CHECK)
    assert FrozenList.of(keys_at(work, home=home)) == keys


def test_a_changed_environment_file_reruns_only_checks_that_run_in_it(
    work: Path,
) -> None:
    write(work / "project/checks.toml", text="")
    write(work / "project/pyproject.toml", text="[tool.pytest]\n")
    locked, loose = (
        Check(
            name=name,
            run=PASS,
            checkers=FrozenList(),
            launches=Launches.PINNED,
            units=Units(grain=PerFile()),
            options=CheckOptions(workspace=workspace),
        )
        for name, workspace in (
            ("locked", Workspace.TRACKED_TREE),
            ("loose", Workspace.CHECKOUT),
        )
    )
    fake = FakeLanguage(declared=FrozenList(locked, loose))
    kept = amend(host(work), to(Host, profile=None))
    first = synced_run(started(work, fake=fake), kept=kept)
    assert told(work, status=first).status == 0
    write(
        work / "project/pyproject.toml", text="[tool.pytest]\nstrict = true\n"
    )
    status = synced_run(started(work, fake=fake), kept=kept)
    assert FrozenOrderedSet.of(
        (name, found) for name, _, found in told(work, status=status).statuses()
    ) == FrozenOrderedSet(("locked", "passed"), ("loose", "recorded"))


def test_a_command_check_runs_its_arguments_with_the_pins_and_the_pinned_python_first(
    work: Path,
) -> None:
    write(work / "project/checks.toml", text=COMMAND_CHECK)
    fake = FakeLanguage(declared=FrozenList(check("lint")))
    begun = started(
        work,
        fake=fake,
        environment=FrozenOrderedDict.of({"NODE": "0.0.1", "LANG": "sv"}),
    )
    tools, seen = watched(work)
    assert run(amend(begun, to(Run, tools=tools)), host=host(work)) == 0
    _, scrub = told(work, status=0).checks
    assert (scrub.kind, scrub.check, scrub.scope, scrub.status) == (
        "command",
        "scrub",
        ".",
        "passed",
    )
    assert scrub.logged is not None
    assert scrub.logged.log == str(work / "logs/scrub.log")
    assert (
        read(Path(scrub.logged.log))
        == "scrub --check --at=26.13.1\n/pinned/bin\n\n"
    )
    _, command_check = seen.seen()
    assert command_check.cwd == str(work / "project")
    assert command_check.env == FrozenOrderedDict.of({
        **PINS.versions(),
        "PATH": f"/pinned/bin{pathsep}/usr/bin",
        "XDG_CACHE_HOME": str(work / "cache"),
        "LANG": "sv",
    })
    assert recorded(work) == ("passed", "passed")
    again = run_fake(work, fake=(check("lint"),))
    assert FrozenList.of(again.statuses()) == (
        ("lint", ".", "recorded"),
        ("scrub", ".", "recorded"),
    )
    assert calls(work) == ("pass", "scrub")


def test_a_fixture_command_reuses_only_its_declared_inputs(work: Path) -> None:
    project = work / "project"
    write(
        project / "checks.toml",
        text=f'{COMMAND_CHECK}paths = ["a"]\nreads = ["app.py"]\n',
    )
    fake = (check("lint"),)
    _, original = run_fake(work, fake=fake).checks
    write(project / "b/lib.py", text="VALUE = 2\n")
    _, reused = run_fake(work, fake=fake).checks
    assert (reused.status, reused.key) == ("recorded", original.key)
    write(project / "a/new.py", text="VALUE = 3\n")
    _, added = run_fake(work, fake=fake).checks
    assert added.status == "passed"
    assert added.key != original.key
    write(project / "app.py", text="VALUE = 4\n")
    _, edited = run_fake(work, fake=fake).checks
    assert edited.key != added.key


def test_a_command_check_naming_an_untracked_path_fails_the_run(
    work: Path,
) -> None:
    write(
        work / "project/checks.toml",
        text=f'{COMMAND_CHECK}paths = ["checks.toml", "absent"]\n',
    )
    found = run_fake(work, fake=(check("lint"),))
    assert not found.checks
    assert (found.status, found.run.status) == (2, "error")
    [error] = found.run.errors
    assert error.startswith("python command scrub: `absent` is no folder")
    assert_lines_name_the_fix(found.run.errors)
    assert not calls(work)


def test_a_declared_check_whose_program_is_missing_fails(work: Path) -> None:
    write(
        work / "project/checks.toml",
        text=COMMAND_CHECK.replace('"scrub"', f'"{ABSENT}"'),
    )
    found = run_fake(work, fake=())
    [scrub] = found.checks
    assert (scrub.status, scrub.reason) == (
        "failed",
        Reason(text=f"{ABSENT} not installed", fix=f"install {ABSENT}"),
    )
    assert not calls(work)


def test_a_program_is_looked_for_on_its_path_or_in_its_folder(
    work: Path,
) -> None:
    write(
        work / "project/checks.toml",
        text=COMMAND_CHECK
        + COMMAND_CHECK.replace('name = "scrub"', 'name = "local"').replace(
            '["scrub"',
            '["tools/scrub"',
        ),
    )
    asked = Spy[tuple[str, str]]()

    def asking(lookup: ProgramLookup) -> str:
        asked.record((lookup.program, lookup.environment.get("PATH", "")))
        return lookup.program

    local = Command(argv=FrozenList("bin/pass"), cwd="a")
    fake = FakeLanguage(declared=FrozenList(check("lint", command=local)))
    begun = started(work, fake=fake)
    tools = Tools(run=begun.tools.run, locate=asking)
    assert run(amend(begun, to(Run, tools=tools)), host=host(work)) == 0
    assert FrozenList.of(told(work, status=0).statuses()) == (
        ("lint", ".", "passed"),
        ("scrub", ".", "passed"),
        ("local", ".", "passed"),
    )
    command_check_path = f"/pinned/bin{pathsep}/usr/bin"
    assert asked.seen() == (
        (str(work / "project/a/bin/pass"), "/usr/bin"),
        ("scrub", command_check_path),
        (str(work / "project/tools/scrub"), command_check_path),
    )


def test_a_command_check_runs_on_the_plain_path_without_a_pinned_python(
    work: Path,
) -> None:
    write(work / "project/checks.toml", text=COMMAND_CHECK)
    fake = FakeLanguage(declared=FrozenList())
    without_interpreter = amend(host(work), to(Host, interpreter=None))
    status = run(
        started(work, fake=fake),
        host=without_interpreter,
    )
    assert status == 0
    assert read(work / "logs/scrub.log").splitlines() == [
        "scrub --check --at=26.13.1",
        "/usr/bin",
        "",
    ]


@blocking.step
def handed(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
    return Verdict(
        status=Passed() if FrozenList.of(selected) == ("a", "b") else Failed()
    )


def workspace() -> FakeLanguage:
    return FakeLanguage(
        declared=FrozenList(
            check("format"),
            batch("lint", step=handed),
            Check(
                name="types",
                run=Verdict(status=Skipped(reason=Reason(text="no lock"))),
                checkers=FrozenList(),
            ),
            check("test", command=FAIL),
        ),
        folders=FrozenList("a", "b"),
    )


def test_verify_names_each_check_without_a_pass_and_runs_nothing(
    work: Path,
) -> None:
    write(work / "project/checks.toml", text=COMMAND_CHECK)
    fake = workspace()
    first = run_fake(work, fake=fake, selection=PLAN)
    assert first.status == 1
    assert not calls(work)
    assert not recorded(work)
    every = (
        "python format",
        "python lint",
        "python test",
        "python command scrub",
    )
    assert FrozenList.of(first.missing()) == every
    assert_lines_name_the_fix(first.stderr.splitlines())
    _ = run_fake(work, fake=fake)
    again = run_fake(work, fake=fake, selection=PLAN)
    assert again.status == 1
    assert FrozenList.of(again.missing()) == ("python test",)
    write(work / "project/b/lib.py", text="B = 2\n")
    changed = run_fake(work, fake=fake, selection=PLAN)
    assert FrozenList.of(changed.missing()) == every


def test_a_plan_that_cannot_be_made_is_an_error_told_on_stderr(
    work: Path,
) -> None:
    unknown = amend(PLAN, to(Selection, checks=FrozenList("lnt")))
    found = run_fake(work, fake=(check("lint"),), selection=unknown)
    assert found.status == 2
    assert found.stderr.startswith("the part names the check lnt")
    assert_lines_name_the_fix(found.stderr.splitlines())
    failed = Check(
        name="core",
        run=Verdict(status=Failed(reason=Reason(text="no metadata"))),
        checkers=FrozenList(),
    )
    declared = run_fake(work, fake=(failed,), selection=PLAN)
    assert declared.status == 2
    assert declared.stderr.startswith("core failed without running")
    assert not calls(work)


def test_changing_graph_requires_a_refresh_before_retry(tmp_path: Path) -> None:
    error = runner.unopened(tmp_path, failed=GraphChanged())
    assert f"could not key {tmp_path}" in error
    assert "librarian refresh" in error
    assert_lines_name_the_fix((error,))


def test_verifying_outside_a_checkout_names_the_missing_librarian(
    tmp_path: Path,
) -> None:
    for folder in ("home", "project", "logs"):
        (tmp_path / folder).mkdir()
    outside = run_fake(tmp_path, fake=(), selection=PLAN)
    unkeyed = unverifiable(tmp_path / "project")
    assert (outside.status, outside.stderr) == (2, f"{unkeyed}\n")
    assert_lines_name_the_fix((unkeyed,))


def test_verifying_an_unknown_check_ends_the_run_as_an_error(
    work: Path,
) -> None:
    unknown = Selection(mode="verify", checks=FrozenList("lnt"))
    found = run_fake(work, fake=(check("lint"),), selection=unknown)
    assert not found.checks
    assert (found.status, found.run.status) == (2, "error")
    assert_lines_name_the_fix(found.run.errors)


def absent(_lookup: ProgramLookup) -> None:
    return None


def test_a_recorded_pass_needs_no_program_to_prove_it(work: Path) -> None:
    lint = FakeLanguage(declared=FrozenList(check("lint")))
    assert FrozenList.of(run_fake(work, fake=lint).statuses()) == (
        ("lint", ".", "passed"),
    )
    assert calls(work) == ("pass",)
    begun = started(work, fake=lint)
    bare = amend(
        begun, to(Run, tools=Tools(run=begun.tools.run, locate=absent))
    )
    status = run(bare, host=host(work))
    assert FrozenList.of(told(work, status=status).statuses()) == (
        ("lint", ".", "recorded"),
    )
    assert status == 0
    assert not calls(work)


def test_a_check_that_meets_a_file_not_in_utf8_fails_naming_it(
    work: Path,
) -> None:
    _ = (work / "project" / "broken.txt").write_bytes(b"\xe9")
    found = run_fake(
        work,
        fake=(
            Check(
                name="read",
                run=Whole(run=partial(read_check, PurePosixPath("broken.txt"))),
                checkers=FrozenList(),
            ),
        ),
    )
    [result] = found.of("read")
    assert result.status == "failed"
    assert result.reason is not None
    assert result.reason.text.startswith("broken.txt is not UTF-8: ")
    assert result.logged is not None
    assert read(Path(result.logged.log)).startswith(
        "read: broken.txt is not UTF-8: "
    )
    assert not recorded(work)


def test_a_failed_command_without_a_reason_names_its_last_line(
    work: Path,
) -> None:
    [failing] = run_fake(work, fake=(check("lint", command=FAIL),)).checks
    assert failing.reason == Reason(text="/usr/bin", fix=None)


@record
class FixtureLanguage:
    edges: FrozenOrderedDict[str, FrozenList[str]]

    @staticmethod
    def tools(
        _standards: str,
        /,
        **_: str,
    ) -> Result[FrozenList[Tool], Malformed]:
        return Ok(FrozenList())

    @staticmethod
    def unready(_: str, _pins: OrderedMapping[str, str], /) -> None:
        return None

    @staticmethod
    def toolchain(_: Context, /) -> str:
        return "fixture 1.0"

    def packages(self, _: Context, /) -> FrozenList[str]:
        return FrozenList.of(self.edges)

    @staticmethod
    def checks(_: Context, /) -> FrozenList[Check]:
        return FrozenList(batch("lint", step=linted))


@blocking.step
def linted(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
    return Verdict(
        status=Passed()
        if FrozenList.of(selected) == ("lib", "app")
        else Failed()
    )


def fixture_run(work: Path, selection: Selection) -> int:
    language = FixtureLanguage(
        edges=FrozenOrderedDict.of({
            "lib": FrozenList(),
            "app": FrozenList("lib"),
        }),
    )
    found = Package(
        language="fixture",
        files=Files(files=FrozenList(), tests=FrozenList()),
        tools=language.tools,
        checks=blocking.step(language.checks),
        toolchain=language.toolchain,
        packages=language.packages,
    )
    return run(
        Run(
            package=found,
            selection=selection,
            project=work / "project",
            home=work / "home",
            pins=PINS,
            logs=work / "logs",
            tools=fake_tools(work / "logs"),
            environment=FrozenOrderedDict.of({"PATH": "/usr/bin"}),
            languages=FrozenOrderedDict(),
        ),
        host=host(work),
    )


def test_the_core_plans_keys_records_and_verifies_a_fixture_language(
    work: Path,
) -> None:
    write(work / "project/lib/core.fx", text="lib\n")
    write(work / "project/app/main.fx", text="app\n")
    ran = told(work, status=fixture_run(work, Selection()))
    assert FrozenList.of(ran.statuses()) == (("lint", ".", "passed"),)
    assert FrozenOrderedSet.of(result.language for result in ran.checks) == (
        FrozenOrderedSet("fixture")
    )
    assert recorded(work) == ("passed",)
    verified = told(work, status=fixture_run(work, Selection(mode="verify")))
    assert verified.status == 0
    assert FrozenList.of(verified.statuses()) == (("lint", ".", "recorded"),)
    write(work / "project/lib/core.fx", text="lib 2\n")
    unproven = told(work, status=fixture_run(work, Selection(mode="verify")))
    assert unproven.status == 1
    assert FrozenList.of(unproven.statuses()) == (("lint", ".", "unproven"),)


CHARGED: Final = FrozenOrderedSet(PurePosixPath("a.py"), PurePosixPath("b.py"))


def charged_file(path: PurePosixPath) -> bool:
    return path in CHARGED


def per_file(finding: Finding, *, status: Passed | Failed) -> Check:
    @blocking.step
    def lint(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert not selected
        return Verdict(status=status, findings=FrozenList(finding))

    return Check(
        name="lint",
        run=lint,
        checkers=FrozenList(),
        units=Units(
            grain=PerFile(
                files=Matching(wanted=charged_file),
            ),
        ),
    )


@pytest.mark.parametrize("path", FrozenList(None, PurePosixPath("a.py")))
def test_advice_on_a_passing_check_keeps_the_pass_for_every_file(
    work: Path,
    path: PurePosixPath | None,
) -> None:
    project = work / "project"
    write(project / "a.py", text=LIB)
    write(project / "b.py", text=LIB)
    warning = Finding(rule="lint", message="advice", path=path)
    checks = (per_file(warning, status=Passed()),)
    ran = run_fake(work, fake=checks)
    assert ran.status == 0
    assert any(warning in line.findings for line in ran.of("lint"))
    verified = run_fake(work, fake=checks, selection=Selection(mode="verify"))
    assert FrozenList.of(verified.statuses()) == (
        ("lint", "a.py", "recorded"),
        ("lint", "b.py", "recorded"),
    )


def test_a_finding_fails_only_the_unit_of_the_file_that_holds_it(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "a.py", text=LIB)
    write(project / "b.py", text=LIB)
    finding = Finding(
        rule="lint",
        message="a is wrong",
        path=PurePosixPath("a.py"),
        line=1,
    )
    found = run_fake(work, fake=(per_file(finding, status=Failed()),))
    assert FrozenList.of(found.statuses()) == (
        ("lint", "a.py", "failed"),
        ("lint", "b.py", "passed"),
    )
    (failed, passed) = found.of("lint")
    assert (FrozenList.of(failed.findings), FrozenList.of(passed.findings)) == (
        FrozenList(finding),
        FrozenList(),
    )
    assert recorded(work) == ("failed", "passed")


def test_a_finding_without_a_path_fails_every_unit_and_says_why(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "a.py", text=LIB)
    write(project / "b.py", text=LIB)
    finding = Finding(rule="lint", message="something is wrong")
    found = run_fake(work, fake=(per_file(finding, status=Failed()),))
    assert FrozenList.of(found.statuses()) == (
        ("lint", "a.py", "failed"),
        ("lint", "b.py", "failed"),
    )
    assert FrozenOrderedSet.of(each.reason for each in found.of("lint")) == (
        FrozenOrderedSet(
            Reason(
                text="a finding names no path of a unit in this run, so every unit fails",
                fix="report each finding with the path of the file it is in",
            )
        )
    )
    assert not recorded(work)


@pytest.mark.parametrize("mode", FrozenList("run", "verify"))
def test_a_missing_checker_fails_the_plan(work: Path, mode: Mode) -> None:
    lint = amend(
        check("lint"),
        to(
            Check,
            checkers=FrozenList(
                Checker(module=module_name("app"), qualname="judge")
            ),
        ),
    )
    found = run_fake(work, fake=(lint,), selection=Selection(mode=mode))
    assert (found.status, found.run.status) == (2, "error")
    [error] = found.run.errors
    assert error.startswith("python lint: app.judge names no function")
    assert not found.checks
    assert not calls(work)


def test_a_checker_lost_after_running_fails_without_recording(
    work: Path,
) -> None:
    checker = work / "project/app.py"
    write(checker, text=LIB)

    @blocking.step
    def rename(_: Context) -> Verdict:
        write(checker, text=LIB.replace("def f(", "def renamed("))
        return Verdict(status=Passed())

    lint = Check(
        name="lint",
        run=Whole(run=rename),
        checkers=FrozenList(Checker(module=module_name("app"), qualname="f")),
    )
    found = run_fake(work, fake=(lint,))
    assert FrozenList.of(found.statuses()) == (("lint", ".", "passed"),)
    assert (found.status, found.run.status) == (2, "error")
    [error] = found.run.errors
    assert error.startswith("python lint: app.f names no function")
    assert not recorded(work)


def test_a_failed_mutation_replan_clears_initial_units(work: Path) -> None:
    write(work / "project/lib.py", text=LIB)
    given = Spy[FrozenList[str]]()

    @blocking.step
    def measure(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        given.record(FrozenList.of(each.scope for each in definitions))
        return Verdict(status=Passed())

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=measure),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py))
        ),
    )
    begun = started(
        work,
        fake=FakeLanguage(declared=FrozenList(mutation)),
        selection=MUTATE,
    )
    ready = raised(
        runner.prepared(begun, host=host(work)) > runtime.run(core_limit=1)
    )
    initial = raised(
        runner.initial(
            ready.session, project=ready.project, errors=FrozenList()
        )
        > runtime.run(core_limit=1)
    )
    assert initial.plan is not None
    assert initial.plan.checks.get("python mutation")
    missing = amend(
        mutation,
        to(
            Check,
            checkers=FrozenList(
                Checker(module=module_name("lib"), qualname="missing")
            ),
        ),
    )
    declared = ready.session.declared
    changed = amend(declared, to(type(declared), checks=FrozenList(missing)))
    replanned = raised(
        runner.initial(
            amend(ready.session, to(Session, declared=changed)),
            project=ready.project,
            errors=FrozenList(),
        )
        > runtime.run(core_limit=1)
    )
    [error] = replanned.errors
    assert error.startswith("python mutation: lib.missing names no function")
    assert replanned.plan is not None
    assert not replanned.plan.checks.get("python mutation")
    assert not given.seen()


def no_rules() -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict()


def test_matching_files_with_no_rule_units_fail_the_plan(work: Path) -> None:
    rules = amend(
        check("lint"), to(Check, units=Units(grain=PerRule(rules=no_rules)))
    )
    found = run_fake(work, fake=(rules,))
    assert (found.status, found.run.status) == (2, "error")
    [error] = found.run.errors
    assert error.startswith("python lint [a/lib.py]: no rules were supplied")
    assert not found.checks
    assert not calls(work)


def test_a_keyed_rule_scan_reads_every_file_when_one_file_is_stale(
    work: Path,
) -> None:
    def rules() -> FrozenOrderedDict[str, PurePosixPath]:
        definition = PurePosixPath(work) / "project/app.py"
        return FrozenOrderedDict(("first", definition), ("second", definition))

    @blocking.step
    def scan(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert FrozenList.of(selected) == ("a/lib.py", "app.py", "b/lib.py")
        return Verdict(status=Passed())

    declaration = Check(
        name="rules",
        run=scan,
        checkers=FrozenList(),
        units=Units(grain=PerRule(rules=rules)),
    )
    begin = started(work, fake=FakeLanguage(declared=FrozenList(declaration)))
    kept = host(work)
    fresh = synced_run(begin, kept=kept)
    first = told(work, status=fresh)
    assert FrozenList.of((row.scope, row.status) for row in first.checks) == (
        ("a/lib.py", "passed"),
        ("app.py", "passed"),
        ("b/lib.py", "passed"),
    )
    assert all(row.key is not None for row in first.checks)
    _ = (work / "project/a/lib.py").write_text("changed = True\n")
    again = synced_run(begin, kept=kept)
    second = told(work, status=again)
    assert FrozenList.of((row.scope, row.status) for row in second.checks) == (
        ("app.py", "recorded"),
        ("b/lib.py", "recorded"),
        ("a/lib.py", "passed"),
    )


def test_an_unused_exception_fails_one_file_of_a_rule_scan(work: Path) -> None:
    def rules() -> FrozenOrderedDict[str, PurePosixPath]:
        definition = PurePosixPath(work) / "project/app.py"
        return FrozenOrderedDict(("first", definition))

    unused = Finding(
        rule="first", path=EXCEPTIONS, message="matches no finding"
    )
    wrong = Finding(
        rule="first", path=PurePosixPath("b/lib.py"), line=1, message="wrong"
    )

    @blocking.step
    def scan(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert FrozenList.of(selected) == ("a/lib.py", "app.py", "b/lib.py")
        return Verdict(status=Failed(), findings=FrozenList(unused, wrong))

    declaration = Check(
        name="rules",
        run=scan,
        checkers=FrozenList(),
        units=Units(grain=PerRule(rules=rules)),
    )
    begin = started(work, fake=FakeLanguage(declared=FrozenList(declaration)))
    kept = host(work)
    for reused in FrozenList("passed", "recorded"):
        found = told(work, status=synced_run(begin, kept=kept))
        assert FrozenOrderedSet.of(
            (row.scope, row.status, row.findings) for row in found.checks
        ) == FrozenOrderedSet(
            ("a/lib.py", "failed", FrozenList(unused)),
            ("app.py", reused, FrozenList[Finding]()),
            ("b/lib.py", "failed", FrozenList(wrong)),
        )


DIAGNOSTICS: Final = FrozenList(
    Finding(rule="first", path=PurePosixPath("a/lib.py"), line=1, message="a"),
    Finding(rule="second", path=PurePosixPath("b/lib.py"), line=2, message="b"),
    Finding(rule="first", path=PurePosixPath("b/lib.py"), line=4, message="c"),
)


@pytest.mark.parametrize(
    "findings", FrozenList(FrozenList[Finding](), DIAGNOSTICS)
)
def test_a_fresh_rule_scan_reports_once_and_keeps_every_diagnostic(
    work: Path,
    findings: OrderedSequence[Finding],
) -> None:
    def rules() -> FrozenOrderedDict[str, PurePosixPath]:
        definition = PurePosixPath(work) / "project/app.py"
        return FrozenOrderedDict(("first", definition), ("second", definition))

    @blocking.step
    def scan(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert FrozenList.of(selected) == ("a/lib.py", "app.py", "b/lib.py")
        return Verdict(
            status=Failed() if findings else Passed(),
            findings=FrozenList.of(findings),
        )

    declaration = Check(
        name="rules",
        run=scan,
        checkers=FrozenList(),
        units=Units(grain=PerRule(rules=rules)),
    )
    begin = started(work, fake=FakeLanguage(declared=FrozenList(declaration)))
    for _ in range(2):
        unconfined = amend(host(work), to(Host, profile=None))
        result = synced_run(begin, kept=unconfined)
        report = told(work, status=result)
        [row] = report.checks
        assert row.scope == "."
        assert row.key is None
        assert row.status == ("failed" if findings else "passed")
        assert row.findings == findings
        assert row.logged is not None
    assert not recorded(work)
