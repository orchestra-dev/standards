from contextlib import contextmanager
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from itertools import count
from os import pathsep
from pathlib import Path, PurePosixPath
from typing import Final, Never, final
lazy from collections.abc import Generator, Iterator

import pygit2
import pytest
import std.files
from librarian.core.hermetic import (
    EnvironmentFailed,
    InstallationScope,
    Isolation,
    ProcessProfile,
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
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, Scope, Steps, do
from std.files import temp_directory
from std.record import record
from std.result import Ok, Result, raised, value
from std.schema import Malformed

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
from checks.plan.budget import CheckTimeoutError
from checks.plan.declaration import (
    Check,
    Checker,
    CheckOptions,
    Command,
    Definition,
    Finished,
    Invocation,
    Mode,
    PerDefinition,
    ProgramLookup,
    Tools,
    Whole,
    Workspace,
)
from checks.plan.package import Package, Run
from checks.plan.receipts import IMPORTED
from checks.plan.results import Logged
from checks.plan.selection import Selection
from checks.plan.stream import CheckLine, Indexing, RunResult
from checks.plan.units import Matching, PerFile, PerMutant, PerRule, Units
from checks.runtime import queue_evidence, runner
from checks.runtime.runner import defer, run, unkept, unverifiable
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
lazy from checks.plan.tools import Tool

EDIT: Final = Command(argv=FrozenList(("edit", "app.py")))


COMMAND_CHECK: Final = """\
[[check]]
name = "scrub"
command = ["scrub", "--check", "--at=$NODE"]
tools = ["NODE"]
"""


def test_process_isolation_is_only_requested_for_an_ordinary_local_run(
    work: Path,
) -> None:
    begun = started(
        work, fake=FakeLanguage(declared=FrozenList((check("rules"),)))
    )
    controlled = host(work)
    session = runner.prepared(
        begun, host=replace(controlled, profile=None)
    ).session
    for language in ("python", "typescript", "rust"):
        package = replace(begun.package, language=language)
        local = replace(session, run=replace(begun, package=package))
        assert runner.local_process(local) == ProcessProfile(
            isolation=Isolation.NAMESPACES
        )
    assert runner.local_process(replace(session, host=controlled)) is None
    for mode in FrozenList[Mode](("queue", "verify", "mutate")):
        alternate = replace(begun, selection=Selection(mode=mode))
        assert runner.local_process(replace(session, run=alternate)) is None
    for name in (
        "CI",
        "GITHUB_ACTIONS",
        "GITHUB_EVENT_NAME",
        IMPORTED,
        queue_evidence.DIRECTORY,
    ):
        external = replace(begun, environment=FrozenOrderedDict(((name, ""),)))
        assert runner.local_process(replace(session, run=external)) is None


def test_only_local_python_tests_can_keep_a_checkout_installation(
    work: Path,
) -> None:
    tracked = CheckOptions(workspace=Workspace.TRACKED_TREE)
    test = replace(check("test"), options=tracked)
    begun = started(work, fake=FakeLanguage(declared=FrozenList((test,))))
    controlled = host(work)
    local = replace(controlled, profile=None)
    session = runner.prepared(begun, host=local).session
    assert (
        runner.installation_scope(test, session=session)
        is InstallationScope.CHECKOUT
    )
    for other in (check("test"), replace(test, name="mutation")):
        assert (
            runner.installation_scope(other, session=session)
            is InstallationScope.RUN
        )
    assert (
        runner.installation_scope(
            test, session=replace(session, host=controlled)
        )
        is InstallationScope.RUN
    )
    for mode in FrozenList[Mode](("queue", "verify")):
        alternate = replace(begun, selection=Selection(mode=mode))
        assert (
            runner.installation_scope(
                test, session=replace(session, run=alternate)
            )
            is InstallationScope.RUN
        )
    typescript = replace(begun.package, language="typescript")
    other_run = replace(begun, package=typescript)
    assert (
        runner.installation_scope(test, session=replace(session, run=other_run))
        is InstallationScope.RUN
    )
    for name in (
        "CI",
        "GITHUB_ACTIONS",
        "GITHUB_EVENT_NAME",
        IMPORTED,
        queue_evidence.DIRECTORY,
    ):
        environment = FrozenOrderedDict(((name, ""),))
        external = replace(begun, environment=environment)
        assert (
            runner.installation_scope(
                test, session=replace(session, run=external)
            )
            is InstallationScope.RUN
        )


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
    (passing,) = found.of("format")
    (failing,) = found.of("lint")
    assert FrozenList(found.statuses()) == (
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
        logged=Logged(log=str(work / "logs/format.log"), seconds=1.0),
        findings=FrozenList(),
    )
    assert failing.logged is not None
    assert failing.logged.log == str(work / "logs/lint.log")
    assert failing.key != passing.key
    assert found.run == RunResult(
        status="failed",
        errors=FrozenList(),
        logs=str(work / "logs"),
        indexing=Indexing(refreshes=2, seconds=2.0),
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
    saved = yield from (
        f"{scratch}\n" >> std.files.write(str, mode="append") >> observed
    ).merged()
    assert saved is None
    return Verdict(status=Passed())


def test_a_check_runs_its_effect_once_and_releases_its_scope(
    work: Path,
) -> None:
    lint = Check(name="lint", run=Whole(run=deferred), checkers=FrozenList())
    (first,) = run_fake(work, fake=(lint,)).checks
    assert first.status == "passed"
    (scratch,) = read(work / "logs/observed").splitlines()
    assert not Path(scratch).exists()
    (again,) = run_fake(work, fake=(lint,)).checks
    assert again.status == "recorded"
    assert read(work / "logs/observed") == f"{scratch}\n"


@contextmanager
def tracked_lease(
    tree: TreeRun | EnvironmentFailed,
    *,
    work: Path,
) -> Generator[TreeRun | EnvironmentFailed]:
    acquired = work / "acquired"
    released = work / "released"
    raised(b"ready" >> std.files.write(bytes) >> acquired > runtime.run)
    try:
        yield tree
    finally:
        raised(b"closed" >> std.files.write(bytes) >> released > runtime.run)


@pytest.mark.parametrize(
    "failure",
    FrozenList((None, EnvironmentFailed(command=FrozenList(("uv", "sync"))))),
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
        found = yield from (acquired >> std.files.read(bytes)).merged()
        assert found == b"ready"
        return Verdict(status=Failed() if failure else Passed())

    attempt = runner.Attempt(
        context=shells.context(work / "project"),
        open_tree=partial(tracked_lease, tree, work=work),
    )
    assert not acquired.exists()
    assert not released.exists()
    result = attempt.perform(inspected)
    expected = Failed if failure else Passed
    assert isinstance(result.status, expected)
    assert released.read_bytes() == b"closed"


def test_a_tree_acquisition_error_fails_before_running_the_check(
    work: Path,
) -> None:
    def refused() -> Never:
        message = "missing tree root"
        raise OSError(message)

    attempt = runner.Attempt(
        context=shells.context(work / "project"), open_tree=refused
    )
    failed = attempt.perform(deferred)
    assert failed.status == Failed(reason=Reason(text="missing tree root"))
    assert not (work / "logs/observed").exists()


def test_a_deferred_check_keeps_its_checker_and_waits_for_the_runner(
    tmp_path: Path,
) -> None:
    observed = tmp_path / "selected"

    def record_selection(
        given: Context,
        *,
        selected: OrderedSequence[str],
    ) -> Verdict:
        _ = (given.logs / "selected").write_text(",".join(selected) + "\n")
        return Verdict(status=Passed(), passed=FrozenOrderedSet(selected))

    step = defer(record_selection)
    assert step.__module__ == record_selection.__module__
    assert step.__qualname__ == record_selection.__qualname__
    inputs = FrozenList(("app.py", "helper.py"))
    pending = step(shells.context(tmp_path, logs=tmp_path), selected=inputs)
    assert not observed.exists()
    assert value(pending > runtime.run) == Verdict(
        status=Passed(), passed=FrozenOrderedSet(inputs)
    )
    assert read(observed) == "app.py,helper.py\n"


def test_a_recorded_pass_is_not_run_again(work: Path) -> None:
    (first,) = run_fake(work, fake=(check("lint"),)).checks
    assert calls(work) == ("pass",)
    again = run_fake(work, fake=(check("lint"),))
    assert again.checks == (replace(first, status="recorded", logged=None),)
    assert (again.status, again.run.status) == (0, "passed")
    assert not calls(work)


class StandardsCheckout(Enum):
    SIBLING = auto()
    NESTED = auto()
    LINKED_WORKTREE = auto()


def with_standards_check(work: Path, *, home: Path) -> Run:
    checker = Checker(module=module_name("standards"), qualname="lint")
    lint = Check(name="lint", run=PASS, checkers=FrozenList((checker,)))
    fake = FakeLanguage(declared=FrozenList((lint,)))
    return replace(
        started(work, fake=fake),
        home=home,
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
    (first,) = ran.of("lint")
    _ = commit_index(home)
    (next_head,) = reported_sync(work, begun=begun).of("lint")
    assert next_head.status == "passed"
    assert next_head.key != first.key


def test_standards_in_a_project_subfolder_looks_up_the_checker_in_the_project(
    work: Path,
) -> None:
    home = work / "project/standards"
    home.mkdir()
    begun = with_standards_check(work, home=home)
    found = reported_sync(work, begun=begun)
    (error,) = found.run.errors
    assert "standards.lint names no function in the checkout" in error


def profile_key(work: Path, *, option: str, profile: str) -> str:
    path = work / "project" / profile
    write(path, text="threshold = 7\n")
    command = Command(argv=FrozenList(("pass", option, str(path))))
    lint = replace(
        check("lint", command=command),
        shipped=FrozenList((str(path),)),
    )
    found = run_fake(work, fake=(lint,))
    assert found.status == 0
    (result,) = found.checks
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
    lint = replace(
        check("lint"),
        shipped=FrozenList((path,)),
        units=Units(grain=PerFile()),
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
    lint = replace(check("lint"), shipped=FrozenList((str(rule_file),)))
    assert run_fake(work, fake=(lint,)).status == 0
    verify = Selection(mode="verify")
    assert run_fake(work, fake=(lint,), selection=verify).status == 0

    write(rule_file, text="id: my-other-lint\n")
    assert run_fake(work, fake=(lint,), selection=verify).status == 1
    rule_file.unlink()
    assert run_fake(work, fake=(lint,), selection=verify).status == 1


def test_a_command_runs_in_its_folder_with_its_environment(work: Path) -> None:
    command = Command(
        argv=FrozenList(("pass", "--quiet")),
        env=FrozenOrderedDict.of({"EXTRA": "more", "LANG": "C"}),
        cwd="a",
    )
    fake = FakeLanguage(declared=FrozenList((check("lint", command=command),)))
    begun = started(
        work,
        fake=fake,
        environment=FrozenOrderedDict.of({"HOME": "/home/me", "LANG": "sv"}),
    )
    tools, seen = watched(work)
    status = run(replace(begun, tools=tools), host=host(work))
    assert status == 0
    (given,) = seen.seen()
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
    (lint,) = found.of("lint")
    assert FrozenList(found.statuses()) == (
        ("lint", ".", "passed"),
        ("format", ".", "passed"),
    )
    assert not recorded(work)
    verified = run_fake(
        work,
        fake=(check("lint", command=EDIT), check("format")),
        selection=Selection(mode="verify"),
    )
    assert FrozenList(verified.statuses()) == (
        ("lint", ".", "unproven"),
        ("format", ".", "unproven"),
    )
    (unproven,) = verified.of("lint")
    assert unproven.key not in {lint.key, None}
    assert (verified.status, verified.run.status) == (1, "failed")
    assert calls(work) == ("edit", "pass")


@defer
def changing_modes(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> Verdict:
    assert not selected
    pygit2.Repository(context.project).config.set_multivar(
        "core.filemode", "^", "false"
    )
    return Verdict(status=Passed())


def test_changing_file_mode_tracking_during_a_check_invalidates_the_plan(
    work: Path,
) -> None:
    pygit2.Repository(work / "project").config.set_multivar(
        "core.filemode", "^", "true"
    )
    found = run_fake(
        work, fake=(batch("lint", step=changing_modes), check("format"))
    )
    assert found.status == 2
    assert any("plan changed" in error for error in found.run.errors)
    assert not recorded(work)


@defer
def editing(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    assert FrozenList(selected) == ("a", "b")
    appended("# edited\n", path=context.project / "a/lib.py")
    return Verdict(status=Passed())


def test_a_step_is_handed_the_members_and_an_edit_leaves_it_unrecorded(
    work: Path,
) -> None:
    fake = FakeLanguage(
        declared=FrozenList((batch("lint", step=editing),)),
        folders=FrozenList(("a", "b")),
    )
    found = run_fake(work, fake=fake)
    assert FrozenList(found.statuses()) == (("lint", ".", "passed"),)
    assert not recorded(work)
    assert found.status == 2
    assert any("plan changed" in error for error in found.run.errors)


@defer
def flaky(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    assert not selected
    assert context.snapshot is not None
    return Verdict(status=Flaky())


def test_a_test_that_passed_on_its_retry_is_flaky_and_recorded(
    work: Path,
) -> None:
    tests = Check(name="test", run=flaky, checkers=FrozenList())
    found = run_fake(work, fake=(tests,))
    (result,) = found.checks
    assert result.status == "flaky"
    assert result.logged == Logged(log=str(work / "logs/test.log"), seconds=1.0)
    assert (found.status, found.run.status) == (0, "passed")
    assert recorded(work) == ("passed",)


def test_a_missing_tool_fails_the_check(work: Path) -> None:
    lint = check("lint", command=Command(argv=FrozenList((ABSENT, "check"))))
    found = run_fake(work, fake=(lint,))
    (failed,) = found.checks
    assert (failed.status, failed.reason) == (
        "failed",
        Reason(text=f"{ABSENT} not installed", fix=f"install {ABSENT}"),
    )
    assert failed.logged is None
    assert failed.key is not None
    assert (found.status, found.run.status) == (1, "failed")
    assert not recorded(work)
    assert not calls(work)


@defer
def unable(_: Context) -> Verdict:
    return Verdict(
        status=Skipped(
            reason=Reason(text="requires os.fork", fix="run it on Linux"),
        ),
    )


@defer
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
    assert FrozenList(in_ci.statuses()) == (
        ("test", ".", "failed"),
        ("unused", ".", "skipped"),
    )
    assert FrozenList(told.logged for told in in_ci.checks) == (None, None)
    assert not recorded(work)


def test_a_declared_verdict_is_reported_and_nothing_runs(work: Path) -> None:
    types = Check(
        name="types",
        run=Verdict(status=Skipped(reason=Reason(text="no uv.lock"))),
        checkers=FrozenList(),
    )
    found = run_fake(work, fake=(types,))
    (result,) = found.checks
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
        selection=Selection(checks=FrozenList(("lint",))),
    )
    assert FrozenList(found.statuses()) == (("lint", ".", "passed"),)


def test_an_unknown_check_ends_the_run_as_an_error_before_any_runs(
    work: Path,
) -> None:
    found = run_fake(
        work,
        fake=(check("lint"),),
        selection=Selection(checks=FrozenList(("typo",))),
    )
    assert not found.checks
    assert (found.status, found.run.status) == (2, "error")
    (error,) = found.run.errors
    assert "the part names the check typo" in error
    assert_lines_name_the_fix(found.run.errors)
    assert not calls(work)


def test_a_check_the_run_leaves_out_is_not_keyed(work: Path) -> None:
    mutation = Check(name="mutation", run=FAIL, checkers=FrozenList())
    unpicked = Check(name="types", run=FAIL, checkers=FrozenList())
    found = run_fake(
        work,
        fake=(check("lint"), mutation, unpicked),
        selection=Selection(checks=FrozenList(("lint",))),
    )
    assert FrozenList(found.statuses()) == (("lint", ".", "passed"),)
    assert (found.status, found.run.errors) == (0, ())
    assert len(recorded(work)) == 1


def test_a_declared_check_is_keyed_and_recorded(work: Path) -> None:
    write(work / "project/checks.toml", text=COMMAND_CHECK)
    found = run_fake(work, fake=())
    (scrub,) = found.checks
    assert scrub.status == "passed"
    assert recorded(work) == ("passed",)
    assert FrozenList(
        run_fake(work, fake=(), selection=Selection()).statuses()
    ) == (("scrub", ".", "recorded"),)


def test_out_of_git_every_check_runs_unkeyed_and_the_run_says_why(
    tmp_path: Path,
) -> None:
    for folder in ("home", "project", "logs"):
        (tmp_path / folder).mkdir()
    found = run_fake(tmp_path, fake=(check("lint"),))
    (result,) = found.checks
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
    fake = FakeLanguage(declared=FrozenList((check("lint"),)))
    begun = replace(started(work, fake=fake), home=home)
    status = synced_run(begun, kept=host(work))
    return (found.key for found in told(work, status=status).checks)


def test_an_untracked_file_in_the_project_leaves_the_key(work: Path) -> None:
    home = work / "home"
    keys = FrozenList(keys_at(work, home=home))
    unstaged(work / "project/.scratch-gate.log", text="first run\n")
    assert FrozenList(keys_at(work, home=home)) == keys


def test_an_untracked_exception_leaves_the_key(work: Path) -> None:
    write(work / "project/shared.py", text="def kept() -> None: ...\n")
    tests_lint = Check(
        name="lint",
        run=PASS,
        side="tests",
        checkers=FrozenList(),
    )
    fake = FakeLanguage(declared=FrozenList((tests_lint,)))
    clean = synced_run(started(work, fake=fake), kept=host(work))
    (before,) = told(work, status=clean).checks
    unstaged(
        work / "project/exceptions.toml",
        text=f'{entry("shared.py", rule="unused")}names = ["kept"]\n',
    )
    excepted = synced_run(started(work, fake=fake), kept=host(work))
    (after,) = told(work, status=excepted).checks
    assert after.key == before.key


def test_an_untracked_checks_toml_leaves_the_keys(work: Path) -> None:
    home = work / "home"
    keys = FrozenList(keys_at(work, home=home))
    unstaged(work / "project/checks.toml", text=COMMAND_CHECK)
    assert FrozenList(keys_at(work, home=home)) == keys


def test_a_command_check_runs_its_arguments_with_the_pins_and_the_pinned_python_first(
    work: Path,
) -> None:
    write(work / "project/checks.toml", text=COMMAND_CHECK)
    fake = FakeLanguage(declared=FrozenList((check("lint"),)))
    begun = started(
        work,
        fake=fake,
        environment=FrozenOrderedDict.of({"NODE": "0.0.1", "LANG": "sv"}),
    )
    tools, seen = watched(work)
    assert run(replace(begun, tools=tools), host=host(work)) == 0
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
    assert FrozenList(again.statuses()) == (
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
    (error,) = found.run.errors
    assert error.startswith("python command scrub: `absent` is no folder")
    assert_lines_name_the_fix(found.run.errors)
    assert not calls(work)


def test_a_declared_check_whose_program_is_missing_fails(work: Path) -> None:
    write(
        work / "project/checks.toml",
        text=COMMAND_CHECK.replace('"scrub"', f'"{ABSENT}"'),
    )
    found = run_fake(work, fake=())
    (scrub,) = found.checks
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

    local = Command(argv=FrozenList(("bin/pass",)), cwd="a")
    fake = FakeLanguage(declared=FrozenList((check("lint", command=local),)))
    begun = started(work, fake=fake)
    tools = Tools(run=begun.tools.run, locate=asking)
    assert run(replace(begun, tools=tools), host=host(work)) == 0
    assert FrozenList(told(work, status=0).statuses()) == (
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
    without_interpreter = replace(host(work), interpreter=None)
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


@defer
def handed(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
    return Verdict(
        status=Passed() if FrozenList(selected) == ("a", "b") else Failed()
    )


def workspace() -> FakeLanguage:
    return FakeLanguage(
        declared=FrozenList((
            check("format"),
            batch("lint", step=handed),
            Check(
                name="types",
                run=Verdict(status=Skipped(reason=Reason(text="no lock"))),
                checkers=FrozenList(),
            ),
            check("test", command=FAIL),
        )),
        folders=FrozenList(("a", "b")),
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
    assert FrozenList(first.missing()) == every
    assert_lines_name_the_fix(first.stderr.splitlines())
    _ = run_fake(work, fake=fake)
    again = run_fake(work, fake=fake, selection=PLAN)
    assert again.status == 1
    assert FrozenList(again.missing()) == ("python test",)
    write(work / "project/b/lib.py", text="B = 2\n")
    changed = run_fake(work, fake=fake, selection=PLAN)
    assert FrozenList(changed.missing()) == every


def test_a_plan_that_cannot_be_made_is_an_error_told_on_stderr(
    work: Path,
) -> None:
    unknown = replace(PLAN, checks=FrozenList(("lnt",)))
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
    unknown = Selection(mode="verify", checks=FrozenList(("lnt",)))
    found = run_fake(work, fake=(check("lint"),), selection=unknown)
    assert not found.checks
    assert (found.status, found.run.status) == (2, "error")
    assert_lines_name_the_fix(found.run.errors)


def absent(_lookup: ProgramLookup) -> None:
    return None


def test_a_recorded_pass_needs_no_program_to_prove_it(work: Path) -> None:
    lint = FakeLanguage(declared=FrozenList((check("lint"),)))
    assert FrozenList(run_fake(work, fake=lint).statuses()) == (
        ("lint", ".", "passed"),
    )
    assert calls(work) == ("pass",)
    begun = started(work, fake=lint)
    bare = replace(begun, tools=Tools(run=begun.tools.run, locate=absent))
    status = run(bare, host=host(work))
    assert FrozenList(told(work, status=status).statuses()) == (
        ("lint", ".", "recorded"),
    )
    assert status == 0
    assert not calls(work)


@defer
def timed_out(context: Context) -> Verdict:
    appended("påbörjad\n", path=context.logs / "slow.log")
    raise CheckTimeoutError(ended=FrozenList())


def test_a_timeout_fails_with_its_time_and_log(
    work: Path,
) -> None:
    slow = Check(name="slow", run=Whole(run=timed_out), checkers=FrozenList())
    found = run_fake(work, fake=(slow,), ceiling=1)
    (result,) = found.of("slow")
    assert result.status == "failed"
    log = str(work / "logs/slow.log")
    assert result.reason is not None
    assert result.reason.text.startswith("timed out: ")
    assert result.reason.text.endswith(f"s of 1s; log: {log}")
    assert read(Path(log)) == f"påbörjad\n{result.reason.text}\n"
    assert not recorded(work)


@defer
def ended_before_its_log(_: Context) -> Verdict:
    raise CheckTimeoutError(ended=FrozenList())


def test_a_check_ended_before_it_logs_names_a_log_holding_its_reason(
    work: Path,
) -> None:
    slow = Check(
        name="slow",
        run=Whole(run=ended_before_its_log),
        checkers=FrozenList(),
    )
    found = run_fake(work, fake=(slow,), ceiling=1)
    (result,) = found.of("slow")
    assert result.reason is not None
    assert result.reason.text.endswith(f"; log: {work / 'logs/slow.log'}")
    assert read(work / "logs/slow.log") == f"{result.reason.text}\n"


@pytest.mark.parametrize("name", FrozenList(("lint", "mutation")))
def test_completed_checks_keep_their_timing_and_reusable_pass(
    work: Path,
    name: str,
) -> None:
    seconds = 413
    ticks = count(step=seconds)

    def clock() -> float:
        return float(next(ticks))

    begun = started(
        work,
        fake=FakeLanguage(declared=FrozenList((check(name),))),
        selection=MUTATE if name == "mutation" else Selection(),
    )
    timed = replace(host(work), clock=clock)
    found = told(work, status=synced_run(begun, kept=timed))
    (result,) = found.of(name)
    assert result.logged == Logged(
        log=str(work / f"logs/{name}.log"), seconds=seconds
    )
    assert (found.status, result.status) == (0, "passed")
    assert recorded(work) == ("passed",)
    assert calls(work) == ("pass",)
    repeated = reported_sync(work, begun=begun)
    (again,) = repeated.of(name)
    assert (repeated.status, again.status) == (0, "recorded")
    assert not calls(work)


def test_an_interrupted_mutation_keeps_no_pass(work: Path) -> None:
    mutation = Check(
        name="mutation",
        run=Whole(run=ended_before_its_log),
        checkers=FrozenList(),
    )
    for _ in range(2):
        found = run_fake(work, fake=(mutation,), selection=MUTATE, ceiling=1)
        assert FrozenList(found.statuses()) == (("mutation", ".", "failed"),)
        assert not recorded(work)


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
    (result,) = found.of("read")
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
    (failing,) = run_fake(work, fake=(check("lint", command=FAIL),)).checks
    assert failing.reason == Reason(text="/usr/bin", fix=None)


@final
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
        return FrozenList(self.edges)

    @staticmethod
    def checks(_: Context, /) -> FrozenList[Check]:
        return FrozenList((batch("lint", step=linted),))


@defer
def linted(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
    return Verdict(
        status=Passed() if FrozenList(selected) == ("lib", "app") else Failed()
    )


def fixture_run(work: Path, selection: Selection) -> int:
    language = FixtureLanguage(
        edges=FrozenOrderedDict.of({
            "lib": FrozenList(),
            "app": FrozenList(("lib",)),
        }),
    )
    found = Package(
        language="fixture",
        files=Files(files=FrozenList(), tests=FrozenList()),
        tools=language.tools,
        checks=defer(language.checks),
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
    assert FrozenList(ran.statuses()) == (("lint", ".", "passed"),)
    assert FrozenOrderedSet(result.language for result in ran.checks) == (
        FrozenOrderedSet(("fixture",))
    )
    assert recorded(work) == ("passed",)
    verified = told(work, status=fixture_run(work, Selection(mode="verify")))
    assert verified.status == 0
    assert FrozenList(verified.statuses()) == (("lint", ".", "recorded"),)
    write(work / "project/lib/core.fx", text="lib 2\n")
    unproven = told(work, status=fixture_run(work, Selection(mode="verify")))
    assert unproven.status == 1
    assert FrozenList(unproven.statuses()) == (("lint", ".", "unproven"),)


CHARGED: Final = FrozenOrderedSet((
    PurePosixPath("a.py"),
    PurePosixPath("b.py"),
))


def charged_file(path: PurePosixPath) -> bool:
    return path in CHARGED


def per_file(finding: Finding, *, status: Passed | Failed) -> Check:
    @defer
    def lint(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert not selected
        return Verdict(status=status, findings=FrozenList((finding,)))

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


@pytest.mark.parametrize("path", FrozenList((None, PurePosixPath("a.py"))))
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
    assert FrozenList(verified.statuses()) == (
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
    assert FrozenList(found.statuses()) == (
        ("lint", "a.py", "failed"),
        ("lint", "b.py", "passed"),
    )
    (failed, passed) = found.of("lint")
    assert (FrozenList(failed.findings), FrozenList(passed.findings)) == (
        FrozenList((finding,)),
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
    assert FrozenList(found.statuses()) == (
        ("lint", "a.py", "failed"),
        ("lint", "b.py", "failed"),
    )
    assert FrozenOrderedSet(each.reason for each in found.of("lint")) == (
        FrozenOrderedSet((
            Reason(
                text="a finding names no path of a unit in this run, so every unit fails",
                fix="report each finding with the path of the file it is in",
            ),
        ))
    )
    assert not recorded(work)


@pytest.mark.parametrize("mode", FrozenList(("run", "verify")))
def test_a_missing_checker_fails_the_plan(work: Path, mode: Mode) -> None:
    lint = replace(
        check("lint"),
        checkers=FrozenList((
            Checker(module=module_name("app"), qualname="judge"),
        )),
    )
    found = run_fake(work, fake=(lint,), selection=Selection(mode=mode))
    assert (found.status, found.run.status) == (2, "error")
    (error,) = found.run.errors
    assert error.startswith("python lint: app.judge names no function")
    assert not found.checks
    assert not calls(work)


def test_a_checker_lost_after_running_fails_without_recording(
    work: Path,
) -> None:
    checker = work / "project/app.py"
    write(checker, text=LIB)

    @defer
    def rename(_: Context) -> Verdict:
        write(checker, text=LIB.replace("def f(", "def renamed("))
        return Verdict(status=Passed())

    lint = Check(
        name="lint",
        run=Whole(run=rename),
        checkers=FrozenList((
            Checker(module=module_name("app"), qualname="f"),
        )),
    )
    found = run_fake(work, fake=(lint,))
    assert FrozenList(found.statuses()) == (("lint", ".", "passed"),)
    assert (found.status, found.run.status) == (2, "error")
    (error,) = found.run.errors
    assert error.startswith("python lint: app.f names no function")
    assert not recorded(work)


def test_a_failed_mutation_replan_clears_initial_units(work: Path) -> None:
    write(work / "project/lib.py", text=LIB)
    given = Spy[FrozenList[str]]()

    @defer
    def measure(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        given.record(FrozenList(each.scope for each in definitions))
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
        fake=FakeLanguage(declared=FrozenList((mutation,))),
        selection=MUTATE,
    )
    ready = runner.prepared(begun, host=host(work))
    initial = runner.initial(
        ready.session, project=ready.project, errors=FrozenList()
    )
    assert initial.plan is not None
    assert initial.plan.checks.get("python mutation")
    missing = replace(
        mutation,
        checkers=FrozenList((
            Checker(module=module_name("lib"), qualname="missing"),
        )),
    )
    changed = replace(ready.session.declared, checks=FrozenList((missing,)))
    replanned = runner.initial(
        replace(ready.session, declared=changed),
        project=ready.project,
        errors=FrozenList(),
    )
    (error,) = replanned.errors
    assert error.startswith("python mutation: lib.missing names no function")
    assert replanned.plan is not None
    assert not replanned.plan.checks.get("python mutation")
    assert not given.seen()


def no_rules() -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict()


def test_matching_files_with_no_rule_units_fail_the_plan(work: Path) -> None:
    rules = replace(check("lint"), units=Units(grain=PerRule(rules=no_rules)))
    found = run_fake(work, fake=(rules,))
    assert (found.status, found.run.status) == (2, "error")
    (error,) = found.run.errors
    assert error.startswith("python lint [a/lib.py]: no rules were supplied")
    assert not found.checks
    assert not calls(work)


DIAGNOSTICS: Final = FrozenList((
    Finding(rule="first", path=PurePosixPath("a/lib.py"), line=1, message="a"),
    Finding(rule="second", path=PurePosixPath("b/lib.py"), line=2, message="b"),
    Finding(rule="first", path=PurePosixPath("b/lib.py"), line=4, message="c"),
))


@pytest.mark.parametrize(
    "findings", FrozenList((FrozenList[Finding](), DIAGNOSTICS))
)
def test_a_fresh_rule_scan_reports_once_and_keeps_every_diagnostic(
    work: Path,
    findings: OrderedSequence[Finding],
) -> None:
    def rules() -> FrozenOrderedDict[str, PurePosixPath]:
        definition = PurePosixPath(work) / "project/app.py"
        return FrozenOrderedDict((
            ("first", definition),
            ("second", definition),
        ))

    @defer
    def scan(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert FrozenList(selected) == ("a/lib.py", "app.py", "b/lib.py")
        return Verdict(
            status=Failed() if findings else Passed(),
            findings=FrozenList(findings),
        )

    declaration = Check(
        name="rules",
        run=scan,
        checkers=FrozenList(),
        units=Units(grain=PerRule(rules=rules)),
    )
    begin = started(
        work, fake=FakeLanguage(declared=FrozenList((declaration,)))
    )
    for _ in range(2):
        unconfined = replace(host(work), profile=None)
        result = synced_run(begin, kept=unconfined)
        report = told(work, status=result)
        (row,) = report.checks
        assert row.scope == "."
        assert row.key is None
        assert row.status == ("failed" if findings else "passed")
        assert row.findings == findings
        assert row.logged is not None
    assert not recorded(work)
