from dataclasses import replace
from enum import Enum, auto
from functools import partial
from itertools import count
from os import pathsep
from pathlib import Path, PurePosixPath
from sys import executable
from typing import Annotated, Final, Never, final
lazy from collections.abc import Iterable, Iterator

import pygit2
import pytest
from librarian.core import units
from librarian.core.keys import Version
from librarian.core.python_bindings import ModuleName
from librarian.core.selection import Named, UnknownName
from librarian.core.symbols import Name, QualName
from standards_testkit import shells
from standards_testkit.fakes import ABSENT, PASS, Spy, Told, check
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import GIT, PINS, decode_json, entry, ok
from standards_testkit.runner import (
    FakeLanguage,
    appended,
    batch,
    calls,
    copied,
    fake_tools,
    host,
    indexed,
    read,
    recorded,
    recorded_in,
    run_fake,
    started,
    synced_run,
    told,
    write,
)
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Scope, Steps, do
from std.files import temp_directory
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed, Pattern, camel, keyed

from checks.base.modules import module_name
from checks.base.sides import Files
from checks.base.values import (
    Failed,
    Finding,
    Flaky,
    Passed,
    Reason,
    ScopeName,
    Skipped,
    Verdict,
)
from checks.languages.judging import checkers_of, readable, undecoded
from checks.languages.repository import repository_checks
from checks.plan.declaration import (
    Check,
    Checker,
    CheckOptions,
    Command,
    Definition,
    Finished,
    Invocation,
    JobAllocation,
    MutationPrecision,
    PerDefinition,
    ProgramLookup,
    SeparateStreams,
    Timing,
    Tools,
    Whole,
)
from checks.plan.results import Logged
from checks.plan.selection import Selection
from checks.plan.stream import CheckLine, Indexing, RunResult
from checks.plan.units import (
    Matching,
    PerCase,
    PerFile,
    PerMutant,
    PerRule,
    Units,
)
from checks.plan.verdicts import NOT_STARTED
from checks.runtime import notes, pool, process, runner
from checks.runtime.adapters import completed, offload
from checks.runtime.budget import OverBudgetError
from checks.runtime.git import git, repository
from checks.runtime.package import Package, Run
from checks.runtime.process import SUBPROCESSES, logged
from checks.runtime.runner import (
    UNFETCHED,
    UNSTORED,
    Remote,
    defer,
    run,
    synced,
    unkept,
    unverifiable,
)
from checks.runtime.units import UNPLACED, Grown, keyed_of, units_of
from tests.web_fixtures import web_fixture
lazy from checks.plan.declaration import Context
lazy from checks.plan.selection import Mode
lazy from checks.plan.tools import Tool

FAIL: Final = Command(argv=FrozenList(("fail",)))
EDIT: Final = Command(argv=FrozenList(("edit", "app.py")))
COMMAND_CHECK: Final = """\
[[check]]
name = "scrub"
command = ["scrub", "--check", "--at=$NODE"]
tools = ["NODE"]
"""


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return indexed(tmp_path_factory.mktemp("indexed"))


@pytest.fixture
def work(tmp_path: Path, template: Path) -> Path:
    return copied(template, to=tmp_path)


def watched(work: Path) -> tuple[Tools, Spy[Invocation]]:
    tools = fake_tools(work / "logs")
    seen = Spy[Invocation]()

    def keeping(given: Invocation) -> Finished:
        seen.record(given)
        return tools.run(given)

    return Tools(run=keeping, locate=tools.locate), seen


def file_of(test_id: str) -> str:
    file, _, _ = test_id.partition("::")
    return file


def reported_run(work: Path, *, begun: Run) -> Told:
    status = run(begun, host=host(work))
    return told(work, status=status)


def reported_sync(work: Path, *, begun: Run) -> Told:
    status = synced_run(begun, kept=host(work))
    return told(work, status=status)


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
        indexing=Indexing(refreshes=3, seconds=3.0),
    )
    assert found.status == 1
    assert not found.stderr
    assert recorded(work) == ("passed",)


@do
def deferred(context: Context) -> Steps[Verdict, Never, Scope]:
    scratch = yield from temp_directory(inside=context.logs).merged()
    assert isinstance(scratch, Path)
    assert scratch.is_dir()
    yield from offload(
        partial(appended, f"{scratch}\n", path=context.logs / "observed")
    )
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
    assert checkers_of(step) == checkers_of(record_selection)
    inputs = FrozenList(("app.py", "helper.py"))
    pending = step(shells.context(tmp_path, logs=tmp_path), selected=inputs)
    assert not observed.exists()
    assert completed(pending) == Verdict(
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
    initial = git(
        GIT, "commit", "--allow-empty", "-m", "standards", directory=str(source)
    )
    assert initial.returncode == 0
    if checkout is StandardsCheckout.LINKED_WORKTREE:
        added = git(
            GIT,
            "worktree",
            "add",
            "--detach",
            str(home),
            "HEAD",
            directory=str(source),
        )
        assert added.returncode == 0
        assert (home / ".git").is_file()
    elif checkout is StandardsCheckout.NESTED:
        _ = copied(source, to=home)
    begun = with_standards_check(work, home=home)

    ran = reported_sync(work, begun=begun)
    assert ran.status == 0, ran.run.errors
    (first,) = ran.of("lint")
    advanced = git(
        GIT, "commit", "--allow-empty", "-m", "next", directory=str(home)
    )
    assert advanced.returncode == 0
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
    assert found.status == 0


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


def unstaged(path: Path, *, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")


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


def cloned(work: Path) -> Path:
    clone = work / "clone"
    _ = pygit2.init_repository(str(clone))
    write(clone / "app.py", text="VALUE = 1\n")
    write(clone / "a/lib.py", text="A = 1\n")
    write(clone / "b/lib.py", text="B = 1\n")
    repo = ok(repository(clone))
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    return clone


def test_unscoped_runs_keep_their_passes_local(work: Path) -> None:
    _ = pygit2.init_repository(str(work / "origin.git"), bare=True)
    repo = ok(repository(work / "project"))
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
    repo = ok(repository(work / "project"))
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    signer = pygit2.Signature("test", "test@localhost")
    about = str(repo.create_blob("recorded"))
    ref = "refs/notes/librarian-runs"
    _ = repo.create_note("recorded", signer, signer, about, ref)
    assert run_fake(work, fake=(check("lint"),)).status == 0
    checkout = cloned(work)
    second = ok(repository(checkout))
    held = Spy[str]()

    def keyed(*, unfetched: notes.Failure | None) -> int:
        held.record(second.lookup_note(about, ref).message)
        return 1 if unfetched is not None else 0

    remote = Remote(
        folder=work / "clone",
        mode="verify",
        environment=GIT,
        tools=SUBPROCESSES,
        tell=held.record,
    )
    assert synced(remote, launch=keyed) == 0
    assert held.seen() == ("recorded",)


def test_passes_that_cannot_be_pushed_fail_the_run_and_are_named(
    work: Path,
) -> None:
    repo = ok(repository(work / "project"))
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
    repo = ok(repository(work / "project"))
    _ = repo.remotes.create("origin", str(work / "origin.git"))
    found = run_fake(work, fake=(check("lint"), check("format", command=FAIL)))
    assert found.status == 1
    assert not found.stderr
    assert not recorded_in(work / "origin.git")
    assert recorded(work) == ("passed",)


def test_a_failed_tool_preserves_both_byte_streams_and_the_input(
    tmp_path: Path,
) -> None:
    script = (
        "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); "
        "sys.stderr.buffer.write(b'\\x80error'); sys.exit(7)"
    )
    invocation = Invocation(
        argv=FrozenList((executable, "-c", script)),
        env=FrozenOrderedDict(),
        cwd=str(tmp_path),
        streams=SeparateStreams(stdin=b"\xff\x00\r\n"),
    )
    assert SUBPROCESSES.run(invocation) == Finished(
        status=7, stdout=b"\xff\x00\r\n", stderr=b"\x80error"
    )
    missing = replace(invocation, argv=FrozenList((ABSENT,)))
    refused = SUBPROCESSES.run(missing)
    assert refused.status == NOT_STARTED
    assert ABSENT.encode() in refused.stderr
    assert not refused.stdout


def test_a_logged_command_writes_both_streams_to_its_log(
    tmp_path: Path,
) -> None:
    script = "import os, sys; print(os.getcwd()); sys.stderr.write(os.environ['A']); sys.exit(3)"
    log = tmp_path / "run.log"
    command = Command(
        argv=FrozenList((executable, "-c", script)),
        env=FrozenOrderedDict.of({"A": "given"}),
        cwd=str(tmp_path),
    )
    assert logged(SUBPROCESSES, command=command, log=log) == 3
    assert read(log) == f"{tmp_path}\ngiven"
    missing = replace(command, argv=FrozenList((ABSENT,)))
    assert logged(SUBPROCESSES, command=missing, log=log) == NOT_STARTED
    assert ABSENT in read(log)


PLAN: Final = Selection(mode="verify")
MUTATE: Final = Selection(mode="mutate")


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


def test_verifying_outside_a_checkout_names_the_missing_librarian(
    tmp_path: Path,
) -> None:
    for folder in ("home", "project", "logs"):
        (tmp_path / folder).mkdir()
    outside = run_fake(tmp_path, fake=(), selection=PLAN)
    unkeyed = unverifiable(tmp_path / "project")
    assert (outside.status, outside.stderr) == (2, f"{unkeyed}\n")
    assert_lines_name_the_fix((unkeyed,))


def test_verify_needs_recorded_passes_it_can_fetch_and_read(work: Path) -> None:
    assert_lines_name_the_fix((UNFETCHED,))
    repo = ok(repository(work / "project"))
    _ = repo.remotes.create("origin", str(work / "missing.git"))
    unfetched = run_fake(work, fake=(), selection=PLAN)
    assert unfetched.status == 2
    assert unfetched.stderr.startswith("librarian notes sync failed: ")
    assert unfetched.stderr.endswith(f"\n{UNFETCHED}\n")
    _ = pygit2.init_repository(str(work / "missing.git"), bare=True)
    fetched = run_fake(work, fake=(), selection=PLAN)
    assert (fetched.status, fetched.stderr) == (0, "")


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


def mode_run(
    work: Path,
    project: Path,
    selection: Selection | None = None,
) -> Told:
    fake = FakeLanguage(declared=FrozenList(), made=FrozenList((mode,)))
    given = replace(
        started(work, fake=fake, selection=selection),
        project=project,
    )
    return reported_run(work, begun=given)


def documented_check(
    context: Context,
    *,
    name: str,
    checkers: Iterable[Checker] = (),
) -> Check:
    found = next(
        check
        for check in repository_checks(context, policy=whole, scan=linted)
        if check.name == name
    )
    return replace(found, checkers=FrozenList(checkers))


def docs_run(work: Path, *, project: Path) -> Told:
    fake = FakeLanguage(
        declared=FrozenList(),
        made=FrozenList((
            partial(documented_check, name="doc-links"),
            partial(documented_check, name="glossary"),
            partial(documented_check, name="markdown"),
        )),
    )
    begun = replace(started(work, fake=fake), project=project)
    return reported_run(work, begun=begun)


def docs_keys(run: Told) -> OrderedMapping[str, str | None]:
    return FrozenOrderedDict((line.check, line.key) for line in run.checks)


def test_doc_links_recheck_a_renamed_python_definition(work: Path) -> None:
    project = work / "project"
    document = project / "README.md"
    module = project / "src/demo.py"
    write(document, text="# Demo\n\nUse `demo.parse`.\n")
    write(module, text="def parse(): ...\n")
    before = docs_run(work, project=project)
    assert before.status == 0

    write(module, text="def decode(): ...\n")
    changed = docs_run(work, project=project)
    (stale,) = changed.of("doc-links")
    assert (changed.status, stale.status) == (1, "failed")
    assert stale.key
    assert stale.key != docs_keys(before).get("doc-links")
    assert stale.logged is not None
    assert "README.md:3: `demo.parse`" in read(Path(stale.logged.log))
    assert docs_keys(changed).get("glossary") == docs_keys(before).get(
        "glossary"
    )
    assert docs_keys(changed).get("markdown") == docs_keys(before).get(
        "markdown"
    )

    write(document, text="# Demo\n\nUse `demo.decode`.\n")
    assert docs_run(work, project=project).status == 0


def test_doc_links_follow_reexports_to_the_part_that_defines_them(
    work: Path,
) -> None:
    project = documentation_project(work)
    write(project / "README.md", text="Use `demo.Word.read()`.\n")
    write(
        project / "a/src/demo/__init__.py",
        text="from .words import Entry as Word\n",
    )
    module = project / "a/src/demo/words.py"
    write(module, text="class Entry:\n    def read(self): ...\n")
    assert docs_run(work, project=project).status == 0

    write(module, text="class Entry:\n    def fetch(self): ...\n")
    (changed,) = docs_run(work, project=project).of("doc-links")
    assert changed.status == "failed"


def test_documentation_passes_survive_a_python_test_body_edit(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "README.md", text="See [the test](tests/test_app.py).\n")
    write(project / "GLOSSARY.md", text="**Check**: A named step.\n")
    test = project / "tests/test_app.py"
    write(test, text="def test_app() -> None:\n    assert 1\n")
    before = docs_run(work, project=project)
    assert before.status == 0
    assert all(line.key for line in before.checks)

    write(test, text="def test_app() -> None:\n    assert 2\n")
    after = docs_run(work, project=project)
    assert after.status == 0
    assert docs_keys(after) == docs_keys(before)
    assert all(line.status == "recorded" for line in after.checks)


def documentation_project(work: Path) -> Path:
    project = work / "project"
    write(
        project / "checks.toml",
        text=(
            '[[part]]\nlanguage = "python"\npath = "a"\n'
            '[[part]]\nlanguage = "python"\npath = "."\n'
        ),
    )
    write(project / "README.md", text="See [the child](a/README.md#title).\n")
    write(project / "GLOSSARY.md", text="**Check**: A named step.\n")
    write(project / "a/README.md", text="# Title\n")
    return project


def test_documentation_keys_follow_link_targets_across_parts(
    work: Path,
) -> None:
    project = documentation_project(work)
    child = project / "a"
    root = docs_keys(docs_run(work, project=project))
    nested = docs_keys(docs_run(work, project=child))
    assert all(root.values())
    assert all(nested.values())
    assert FrozenOrderedSet(root.values()).isdisjoint(nested.values())

    write(child / "README.md", text="# Changed\n")
    with_heading = docs_run(work, project=project)
    assert with_heading.status == 1
    changed = docs_keys(with_heading)
    assert changed.get("doc-links") != root.get("doc-links")
    assert changed.get("glossary") == root.get("glossary")
    assert changed.get("markdown") == root.get("markdown")

    _ = (child / "README.md").rename(child / "CLAUDE.md")
    moved = docs_keys(docs_run(work, project=project))
    assert moved.get("doc-links") != changed.get("doc-links")
    assert moved.get("glossary") == root.get("glossary")
    assert moved.get("markdown") == root.get("markdown")


def test_glossary_keys_follow_governed_svg_and_ancestor_glossary(
    work: Path,
) -> None:
    project = documentation_project(work)
    child = project / "a"
    root = docs_keys(docs_run(work, project=project))
    nested = docs_keys(docs_run(work, project=child))

    write(
        child / "drawing.svg",
        text=web_fixture(
            "test_runner/glossary-keys-follow-governed-svg-and-ancestor-glossary.html"
        ),
    )
    with_svg = docs_keys(docs_run(work, project=child))
    assert with_svg.get("glossary") != nested.get("glossary")
    assert with_svg.get("doc-links") == nested.get("doc-links")
    assert with_svg.get("markdown") == nested.get("markdown")
    assert docs_keys(docs_run(work, project=project)) == root

    write(
        child / "drawing.svg",
        text=web_fixture(
            "test_runner/glossary-keys-follow-governed-svg-and-ancestor-glossary-3.html"
        ),
    )
    edited = docs_keys(docs_run(work, project=child))
    assert edited.get("glossary") != with_svg.get("glossary")

    write(
        project / "GLOSSARY.md",
        text="**Check**: A named step.\n_Avoid_: Part\n",
    )
    assert docs_keys(docs_run(work, project=child)).get(
        "glossary"
    ) != edited.get("glossary")


def test_documentation_keys_follow_document_membership_and_specs(
    work: Path,
) -> None:
    project = documentation_project(work)
    before = docs_keys(docs_run(work, project=project))
    document = project / "PRINCIPLES.md"
    write(document, text="Another document.\n")
    added = docs_keys(docs_run(work, project=project))
    assert all(added.get(name) != before.get(name) for name in before)
    document.unlink()
    assert docs_keys(docs_run(work, project=project)) == before

    manifest = project / "checks.toml"
    write(manifest, text='specs = "docs"\n' + read(manifest))
    configured = docs_keys(docs_run(work, project=project))
    assert configured.get("markdown") != before.get("markdown")
    assert configured.get("doc-links") == before.get("doc-links")
    assert configured.get("glossary") == before.get("glossary")


def test_documentation_keys_retain_check_implementation_reads(
    work: Path,
) -> None:
    project = work / "project"
    checker = project / "app.py"
    write(checker, text="def judge() -> int:\n    return 1\n")
    write(project / "README.md", text="# Example\n")
    links = partial(
        documented_check,
        name="doc-links",
        checkers=(Checker(module=module_name("app"), qualname="judge"),),
    )
    fake = FakeLanguage(declared=FrozenList(), made=FrozenList((links,)))
    (before,) = run_fake(work, fake=fake).of("doc-links")
    assert before.key
    write(checker, text="def judge() -> int:\n    return 2\n")
    (after,) = run_fake(work, fake=fake).of("doc-links")
    assert after.key
    assert after.key != before.key


def test_doc_links_key_distinguishes_different_kinds_of_path_targets(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "README.md", text="See [code](a/tool.py) in `tool.py`.\n")
    target = project / "a/tool.py"
    write(target, text="VERSION = 1\n")
    before = docs_run(work, project=project)
    assert before.status == 0

    target.unlink()
    write(target / "inside", text="The link can still resolve to the folder.\n")
    after = docs_run(work, project=project)
    assert after.status == 1
    assert docs_keys(after).get("doc-links") != docs_keys(before).get(
        "doc-links"
    )


def mode_log(found: Told) -> str:
    (result,) = found.of("mode")
    assert result.logged is not None
    return read(Path(result.logged.log))


def staged_script(project: Path) -> Path:
    script = project / "launch now"
    write(script, text="#!/usr/bin/env python3\n")
    script.chmod(0o755)
    write(
        project / "example.txt",
        text="A shell script begins with\n#!/bin/sh\n",
    )
    _ = git(
        GIT,
        "add",
        "--",
        "launch now",
        "example.txt",
        directory=str(project),
    )
    unstaged(project / "untracked", text="#!/usr/bin/env python3\n")
    return script


def test_a_script_mode_change_invalidates_the_mode_pass(work: Path) -> None:
    project = work / "project"
    script = staged_script(project)
    verify = Selection(mode="verify")
    assert FrozenList(mode_run(work, project).statuses()) == (
        ("mode", ".", "passed"),
    )
    assert mode_run(work, project, verify).status == 0
    _ = git(
        GIT,
        "update-index",
        "--chmod=-x",
        "launch now",
        directory=str(project),
    )
    script.chmod(0o644)
    assert mode_run(work, project, verify).status == 1
    unstaged(script, text="Unstaged work\n")
    failed = mode_run(work, project)
    assert failed.status == 1
    assert "git update-index --chmod=+x -- 'launch now'" in mode_log(failed)
    write(project / "exceptions.toml", text=entry("launch now", rule="mode"))
    assert mode_run(work, project).status == 0
    (project / "exceptions.toml").unlink()
    unstaged(script, text="#!/usr/bin/env python3\n")
    script.chmod(0o755)
    _ = git(
        GIT,
        "update-index",
        "--chmod=+x",
        "--",
        "launch now",
        directory=str(project),
    )
    assert mode_run(work, project).status == 0


def test_an_untracked_exception_excuses_no_staged_finding(work: Path) -> None:
    project = work / "project"
    script = staged_script(project)
    _ = git(
        GIT,
        "update-index",
        "--chmod=-x",
        "launch now",
        directory=str(project),
    )
    script.chmod(0o644)
    unstaged(project / "exceptions.toml", text=entry("launch now", rule="mode"))
    failed = mode_run(work, project)
    assert failed.status == 1
    assert "git update-index --chmod=+x -- 'launch now'" in mode_log(failed)
    _ = git(GIT, "add", "--", "exceptions.toml", directory=str(project))
    assert mode_run(work, project).status == 0


def root_script(root: Path) -> Path:
    script = root / "tools/run"
    write(script, text="#!/usr/bin/env python3\n")
    write(root / "package/README.md", text="# Package\n")
    _ = git(GIT, "config", "core.fileMode", "true", directory=str(root))
    script.chmod(0o755)
    _ = git(
        GIT,
        "add",
        "--",
        "tools/run",
        "package/README.md",
        directory=str(root),
    )
    return script


def test_a_nested_project_catches_a_mode_dropped_at_the_root(
    work: Path,
) -> None:
    root = work / "project"
    script = root_script(root)
    nested = root / "package"
    verify = Selection(mode="verify")
    assert mode_run(work, nested).status == 0
    script.chmod(0o644)
    assert mode_run(work, nested, verify).status == 1
    failed = mode_run(work, nested)
    assert failed.status == 1
    assert "chmod +x -- tools/run" in mode_log(failed)
    script.chmod(0o755)
    assert mode_run(work, nested).status == 0
    _ = git(GIT, "config", "core.fileMode", "false", directory=str(root))
    script.chmod(0o644)
    assert mode_run(work, nested).status == 0


@defer
def sleeping(context: Context) -> Verdict:
    script = "import time; print('begun', flush=True); time.sleep(30)"
    argv = FrozenList((executable, "-c", script))
    log = context.logs / "slow.log"
    done = logged(SUBPROCESSES, command=Command(argv=argv), log=log)
    return Verdict(status=Passed() if done == 0 else Failed())


def test_a_check_past_its_budget_fails_with_its_time_and_log(
    work: Path,
) -> None:
    slow = Check(name="slow", run=Whole(run=sleeping), checkers=FrozenList())
    found = run_fake(work, fake=(slow,), ceiling=1)
    (result,) = found.of("slow")
    assert result.status == "failed"
    log = str(work / "logs/slow.log")
    assert result.reason is not None
    assert result.reason.text.startswith("over budget: ")
    assert result.reason.text.endswith(f"s of 1s; log: {log}")
    assert read(Path(log)) == f"begun\n{result.reason.text}\n"
    assert not recorded(work)


@defer
def ended_before_its_log(_: Context) -> Verdict:
    raise OverBudgetError(ended=FrozenList())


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


@pytest.mark.parametrize("seconds", FrozenList((119, 120, 121)))
def test_only_a_mutation_within_policy_leaves_a_reusable_pass(
    work: Path,
    seconds: int,
) -> None:
    ticks = count(step=seconds)

    def clock() -> float:
        return float(next(ticks))

    begun = started(
        work,
        fake=FakeLanguage(declared=FrozenList((check("mutation"),))),
        selection=MUTATE,
    )
    timed = replace(host(work), clock=clock)
    found = told(work, status=synced_run(begun, kept=timed))
    (result,) = found.of("mutation")
    assert result.logged == Logged(
        log=str(work / "logs/mutation.log"), seconds=seconds
    )
    if seconds <= 120:
        assert result.status == "passed"
        assert recorded(work) == ("passed",)
    else:
        assert result.status == "failed"
        assert result.reason is not None
        assert result.reason.text == (
            f"mutation [.] over budget, took 121s with a 120s limit. Log {work / 'logs/mutation.log'}"
        )
        assert result.reason.fix
        assert recorded(work) == ()
    repeated = reported_sync(work, begun=begun)
    (again,) = repeated.of("mutation")
    assert again.status == ("recorded" if seconds <= 120 else "passed")
    assert repeated.status == 0


def test_a_whole_mutation_past_its_budget_can_be_retried(work: Path) -> None:
    mutation = Check(
        name="mutation",
        run=Whole(run=ended_before_its_log),
        checkers=FrozenList(),
        options=CheckOptions(timing=Timing.REPORT),
    )
    for _ in range(2):
        found = run_fake(work, fake=(mutation,), selection=MUTATE, ceiling=1)
        assert FrozenList(found.statuses()) == (("mutation", ".", "failed"),)
        assert not recorded(work)


@defer
def unreadable(context: Context) -> Verdict:
    match readable(context.project, path=PurePosixPath("broken.txt")):
        case Err(error):
            return undecoded(context, check="read", error=error)
        case _:
            return Verdict(status=Passed())


def test_a_check_that_meets_a_file_not_in_utf8_fails_naming_it(
    work: Path,
) -> None:
    _ = (work / "project" / "broken.txt").write_bytes(b"\xe9")
    found = run_fake(
        work,
        fake=(
            Check(
                name="read",
                run=Whole(run=unreadable),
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


@defer
def whole(_: Context) -> Verdict:
    return Verdict(status=Passed())


def mode(context: Context) -> Check:
    found = next(
        check
        for check in repository_checks(context, policy=whole, scan=linted)
        if check.name == "mode"
    )
    return replace(found, checkers=FrozenList())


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


def test_a_parallel_check_is_given_its_part_slot_and_every_free_one(
    work: Path,
) -> None:
    given = Spy[int]()

    @defer
    def seen(context: Context) -> Verdict:
        given.record(context.jobs)
        return Verdict(status=Passed())

    checks = (
        Check(
            name="test",
            run=Whole(run=seen),
            options=CheckOptions(jobs=JobAllocation.SHARED),
            checkers=FrozenList(),
        ),
        Check(name="lint", run=Whole(run=seen), checkers=FrozenList()),
    )
    assert run_fake(work, fake=checks).status == 0
    assert given.seen() == (pool.cores(), 1)
    slots = work / "cache/standards/slots"
    with pool.granted(slots):
        assert (
            run_fake(
                work,
                fake=(
                    Check(
                        name="format",
                        run=Whole(run=seen),
                        options=CheckOptions(jobs=JobAllocation.SHARED),
                        checkers=FrozenList(),
                    ),
                ),
            ).status
            == 0
        )
    assert given.seen() == (pool.cores(), 1, 1)


LIB: Final = "def f():\n    return 1\n\n\ndef g():\n    return 2\n"
TESTED: Final = """\
from lib import {function}


def test_{function}():
    assert {function}()
"""


def collected_module(path: PurePosixPath) -> bool:
    return path.name.startswith("test_")


def case_check(given: Spy[FrozenList[str]], *, failing: Spy[str]) -> Check:
    @defer
    def tested(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        given.record(FrozenList(selected))
        found = FrozenList(
            Finding(
                rule="pytest:failure",
                message="f",
                path=PurePosixPath(file_of(path)),
                line=4,
            )
            for path in failing.seen()
            if path in selected
        )
        return Verdict(status=Failed() if found else Passed(), findings=found)

    return Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
    )


def write_tested(project: Path) -> None:
    write(project / "lib.py", text=LIB)
    for name, function in (("a", "f"), ("b", "g")):
        write(
            project / f"tests/test_{name}.py",
            text=TESTED.format(function=function),
        )
    write(project / "tests/helpers.py", text="VALUE = 1\n")


def test_a_test_pass_is_not_written_after_a_shipped_input_changes(
    work: Path,
) -> None:
    write_tested(work / "project")
    profile = work / "home" / "runtime.toml"
    unstaged(profile, text="threshold = 7\n")

    @defer
    def tested(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        assert selected
        unstaged(profile, text="threshold = 8\n")
        return Verdict(status=Passed())

    tests = Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
        shipped=FrozenList((str(profile),)),
    )
    ran = run_fake(work, fake=(tests,))
    assert ran.run.status == "error"
    assert ran.run.errors == (
        "shipped test inputs changed during the run; fix: restore them and rerun",
    )
    verify = Selection(mode="verify")
    assert run_fake(work, fake=(tests,), selection=verify).status == 1


def test_unaudited_runs_keep_executing_every_test(work: Path) -> None:
    project = work / "project"
    write_tested(project)
    given = Spy[FrozenList[str]]()
    failing = Spy[str]()
    tests = case_check(given, failing=failing)
    both = ("tests/test_a.py::test_f", "tests/test_b.py::test_g")
    assert FrozenList(run_fake(work, fake=(tests,)).statuses()) == (
        ("test", "tests/test_a.py::test_f", "passed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    assert run_fake(work, fake=(tests,)).status == 0
    write(project / "lib.py", text=LIB.replace("return 1", "return 10"))
    assert run_fake(work, fake=(tests,)).status == 0
    write(project / "lib.py", text=LIB.replace("return", "return -"))
    failing.record("tests/test_a.py::test_f")
    assert run_fake(work, fake=(tests,)).status == 1
    stored = run_fake(work, fake=(tests,))
    assert FrozenList(stored.statuses()) == (
        ("test", "tests/test_a.py::test_f", "failed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    (recalled, _) = stored.checks
    assert [each.path for each in recalled.findings] == [
        PurePosixPath("tests/test_a.py"),
    ]
    assert given.seen() == (both,) * 5
    assert not recorded(work)


def test_a_test_pytest_cannot_collect_fails_only_its_own_unit(
    work: Path,
) -> None:
    write_tested(work / "project")
    given = Spy[FrozenList[str]]()
    lost = Spy[str]()
    told = Reason(text="pytest collects no test tests/test_a.py::test_f")

    @defer
    def tested(_: Context, *, selected: OrderedSequence[str]) -> Verdict:
        given.record(FrozenList(selected))
        return Verdict(
            status=Passed(),
            unrun=FrozenOrderedDict(
                (test, told) for test in selected if test in lost.seen()
            ),
        )

    tests = Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
    )
    lost.record("tests/test_a.py::test_f")
    found = run_fake(work, fake=(tests,))
    assert FrozenList(found.statuses()) == (
        ("test", "tests/test_a.py::test_f", "failed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    (uncollected, _) = found.of("test")
    assert uncollected.reason == told
    assert not recorded(work)
    assert FrozenList(run_fake(work, fake=(tests,)).statuses()) == (
        ("test", "tests/test_a.py::test_f", "failed"),
        ("test", "tests/test_b.py::test_g", "passed"),
    )
    assert given.seen() == (
        ("tests/test_a.py::test_f", "tests/test_b.py::test_g"),
        ("tests/test_a.py::test_f", "tests/test_b.py::test_g"),
    )


RECORDER: Final = "librarian.shell.interfaces.recorder"


def committed_tests(project: Path) -> None:
    write(
        project / "pyproject.toml",
        text='[tool.pytest]\npythonpath = ["."]\n',
    )
    _ = git(GIT, "add", "-A", directory=str(project))
    _ = git(
        GIT,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "-m",
        "tests",
        directory=str(project),
    )


def record_tests(
    project: Path,
    *,
    selected: Iterable[str] = ("tests",),
) -> None:
    ran = process.run(
        executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        RECORDER,
        "-p",
        "no:cacheprovider",
        *selected,
        cwd=str(project),
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr


def recorded_tests(project: Path) -> None:
    committed_tests(project)
    record_tests(project)


class SourceChange(Enum):
    UNCHANGED = auto()
    EDITED = auto()


@pytest.mark.parametrize(
    "change", FrozenList((SourceChange.UNCHANGED, SourceChange.EDITED))
)
def test_a_recording_alone_cannot_certify_a_pytest_run(
    work: Path,
    *,
    change: SourceChange,
) -> None:
    project = work / "project"
    source = project / "lib.py"
    write(source, text=LIB)
    write(
        project / "tests/test_a.py",
        text=TESTED.format(function="f"),
    )
    committed_tests(project)

    @defer
    def tested(_context: Context, *, selected: OrderedSequence[str]) -> Verdict:
        record_tests(project, selected=selected)
        if change is SourceChange.EDITED and read(source) == LIB:
            _ = source.write_text(
                LIB.replace("return 1", "return 10"), encoding="utf-8"
            )
        return Verdict(status=Passed())

    tests = Check(
        name="test",
        run=tested,
        units=Units(grain=PerCase(files=Matching(wanted=collected_module))),
        checkers=FrozenList(),
    )
    first = run_fake(work, fake=(tests,))
    assert FrozenList(first.statuses()) == (
        ("test", "tests/test_a.py::test_f", "passed"),
    )
    assert (
        "refs/notes/librarian-runs"
        in pygit2.Repository(str(project)).references
    )
    assert not recorded(work)
    repeated = run_fake(work, fake=(tests,))
    assert FrozenList(repeated.statuses()) == FrozenList(first.statuses())
    assert not recorded(work)
    assert (
        run_fake(work, fake=(tests,), selection=Selection(mode="verify")).status
        == 1
    )


def is_lib_py(path: PurePosixPath) -> bool:
    return path == PurePosixPath("lib.py")


def test_a_slow_function_fails_alone_and_unaudited_siblings_run_again(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    write(project / "tests/test_a.py", text=TESTED.format(function="f"))
    recorded_tests(project)

    @defer
    def measure(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        return Verdict(
            status=Passed(),
            duration_by_scope=FrozenOrderedDict(
                (item.scope, 121 if item.scope == "lib.py::f" else 120)
                for item in definitions
            ),
        )

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=measure),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py))
        ),
    )
    first = run_fake(work, fake=(mutation,), selection=MUTATE)
    assert FrozenList(first.statuses()) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "passed"),
    )
    assert first.status == 1
    assert not recorded(work)
    second = run_fake(work, fake=(mutation,), selection=MUTATE)
    assert FrozenList(second.statuses()) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "passed"),
    )


def test_exact_mutation_reconsiders_each_function_on_a_repeat_run(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    write(project / "tests/test_a.py", text=TESTED.format(function="f"))
    recorded_tests(project)
    seen = Spy[FrozenList[str]]()

    @defer
    def measure(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        seen.record(FrozenList(each.scope for each in definitions))
        return Verdict(
            status=Passed(),
            duration_by_scope=FrozenOrderedDict.of({
                ScopeName("lib.py::f"): 120
            })
            if len(seen.seen()) == 1
            else FrozenOrderedDict(),
        )

    mutation = Check(
        name="mutation",
        run=PerDefinition(
            run=measure, mutation_selection=MutationPrecision.EXACT
        ),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py))
        ),
    )
    for _ in range(3):
        assert FrozenList(
            run_fake(
                work, fake=(mutation,), selection=MUTATE, ceiling=720
            ).statuses()
        ) == (
            ("mutation", "lib.py::f", "passed"),
            ("mutation", "lib.py::g", "passed"),
        )
    assert seen.seen() == (
        ("lib.py::f", "lib.py::g"),
        ("lib.py::f",),
        ("lib.py::g",),
        ("lib.py::f",),
        ("lib.py::g",),
    )


def test_a_covered_check_without_an_enforced_test_runner_executes_every_definition(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    for name, function in (("a", "f"), ("b", "g")):
        write(
            project / f"tests/test_{name}.py",
            text=TESTED.format(function=function),
        )
    recorded_tests(project)
    given = Spy[FrozenList[str]]()
    failing = Spy[str]()

    @defer
    def mutated(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        given.record(FrozenList(each.scope for each in definitions))
        found = FrozenList(
            Finding(
                rule="mutation",
                message="survived",
                path=PurePosixPath(each.path),
                line=each.first,
            )
            for each in definitions
            if each.scope in failing.seen()
        )
        return Verdict(status=Failed() if found else Passed(), findings=found)

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=mutated),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(
                by="test",
                files=Matching(wanted=is_lib_py),
            ),
        ),
    )
    failing.record("lib.py::f")
    assert FrozenList(
        run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
    ) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "passed"),
    )
    assert FrozenList(
        run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
    ) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "passed"),
    )
    write(project / "lib.py", text=LIB.replace("return 1", "return 10"))
    assert run_fake(work, fake=(mutation,), selection=MUTATE).status == 1
    write(project / "lib.py", text=LIB.replace("return 2", "return 20"))
    assert run_fake(work, fake=(mutation,), selection=MUTATE).status == 1
    assert given.seen() == (("lib.py::f", "lib.py::g"),) * 4
    assert not recorded(work)


@pytest.mark.parametrize(
    ("ceiling", "message"),
    FrozenList((
        (1, "not measured: mutation run budget exhausted"),
        (600, "over budget: "),
    )),
)
def test_a_mutation_measure_past_its_budget_stays_unrecorded(
    work: Path,
    ceiling: int,
    message: str,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    write(project / "tests/test_a.py", text=TESTED.format(function="f"))
    recorded_tests(project)

    @defer
    def mutated(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        assert definitions
        raise OverBudgetError(ended=FrozenList())

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=mutated),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(
                by="test",
                files=Matching(wanted=is_lib_py),
            ),
        ),
        options=CheckOptions(timing=Timing.REPORT),
    )
    found = run_fake(work, fake=(mutation,), selection=MUTATE, ceiling=ceiling)
    assert FrozenList(found.statuses()) == (
        ("mutation", "lib.py::f", "failed"),
        ("mutation", "lib.py::g", "failed"),
    )
    (unmeasured, _) = found.of("mutation")
    assert unmeasured.logged is not None
    told = Path(unmeasured.logged.log).read_text(encoding="utf-8")
    assert told.startswith(message)
    assert recorded(work) == ()


def test_a_covered_batch_past_its_budget_fails_only_its_own_units(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "lib.py", text=LIB)
    for name, function in (("a", "f"), ("b", "g")):
        write(
            project / f"tests/test_{name}.py",
            text=TESTED.format(function=function),
        )
    recorded_tests(project)
    given = Spy[FrozenList[str]]()

    @defer
    def mutated(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        scopes = FrozenList(each.scope for each in definitions)
        given.record(scopes)
        if "lib.py::g" in scopes:
            raise OverBudgetError(ended=FrozenList())
        return Verdict(
            status=Passed(),
            duration_by_scope=FrozenOrderedDict.of({
                ScopeName("lib.py::f"): 120
            }),
        )

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=mutated),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(
                by="test",
                files=Matching(wanted=is_lib_py),
            ),
        ),
    )
    found = run_fake(work, fake=(mutation,), selection=MUTATE)
    assert FrozenList(found.statuses()) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "failed"),
    )
    assert given.seen() == (
        ("lib.py::f", "lib.py::g"),
        ("lib.py::f",),
        ("lib.py::g",),
    )
    assert not recorded(work)
    assert FrozenList(
        run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
    ) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "failed"),
    )
    assert given.seen().count(("lib.py::g",)) == 2

    write(project / "lib.py", text=LIB.replace("return 1", "return 10"))
    assert FrozenList(
        run_fake(work, fake=(mutation,), selection=MUTATE).statuses()
    ) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "failed"),
    )
    assert given.seen()[-2:] == (("lib.py::f",), ("lib.py::g",))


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
        FrozenOrderedSet((UNPLACED,))
    )
    assert not recorded(work)


class LibrarianReply(Enum):
    MISSING = auto()
    UNKNOWN_NAME = auto()


@pytest.mark.parametrize("reply", FrozenList(LibrarianReply))
def test_a_unit_without_a_key_reports_the_cause(
    *,
    reply: LibrarianReply,
) -> None:
    unknown = UnknownName(
        name=Named(
            module=ModuleName("checker"),
            qualname=QualName(parts=FrozenList((Name("absent"),))),
        )
    )
    scope = Grown(
        scope=ScopeName("."),
        checks=FrozenList((
            units.Check(
                tool=units.Tool(
                    name=units.ToolName("lint"), version=Version("1")
                ),
                rule=units.RuleTool(id=units.RuleId("lint")),
                config=FrozenList(),
                reach=units.Local(),
            ),
        )),
        subject=units.Whole(),
    )
    keys = FrozenOrderedDict(
        (unit, unknown)
        for unit in units_of((scope,))
        if reply is LibrarianReply.UNKNOWN_NAME
    )
    found = keyed_of(
        scope,
        check="python lint",
        keys=keys,
    )
    cause = (
        "librarian returned no key"
        if reply is LibrarianReply.MISSING
        else "checker:absent names no symbol"
    )
    assert found == (
        f"python lint [.]: {cause};"
        " fix: correct the inputs and refresh librarian"
    )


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
    assert initial.units.get("python mutation")
    missing = replace(
        mutation,
        checkers=FrozenList((
            Checker(module=module_name("lib"), qualname="missing"),
        )),
    )
    replanned = runner.checked(initial, missing, session=ready.session)
    (error,) = replanned.errors
    assert error.startswith("python mutation: lib.missing names no function")
    assert not replanned.units.get("python mutation")
    assert not given.seen()


def no_rules() -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict()


def test_matching_files_with_no_rule_units_fail_the_plan(work: Path) -> None:
    rules = replace(check("lint"), units=Units(grain=PerRule(rules=no_rules)))
    found = run_fake(work, fake=(rules,))
    assert (found.status, found.run.status) == (2, "error")
    (error,) = found.run.errors
    assert error.startswith("python lint [a/lib.py]: no units were planned")
    assert not found.checks
    assert not calls(work)


def test_an_empty_test_selection_can_run_and_verify(work: Path) -> None:
    given = Spy[FrozenList[str]]()
    tests = case_check(given, failing=Spy[str]())
    assert run_fake(work, fake=(tests,)).status == 0
    assert run_fake(work, fake=(tests,), selection=PLAN).status == 0
    assert not given.seen()


def telemetry_lines(home: Path) -> Iterator[TelemetrySpan]:
    target = home / ".local/share/telemetry/standards"
    return (
        span
        for path in target.glob("traces-*.jsonl")
        for span in spans_from(path)
    )


def spans_from(path: Path) -> Iterator[TelemetrySpan]:
    return (
        span
        for line in path.read_text(encoding="utf-8").splitlines()
        for span in spans_in(line)
    )


def spans_in(line: str) -> Iterator[TelemetrySpan]:
    request = decode_json(line, schema=TelemetryRequest)
    return (
        span
        for resource in request.resource_spans
        for span in resource_spans(resource)
    )


def resource_spans(resource: TelemetryResource) -> Iterator[TelemetrySpan]:
    return (span for scope in resource.scope_spans for span in scope.spans)


@final
@record
class TelemetryAttribute:
    key: str
    value: FrozenOrderedDict[str, str]


@final
@record
class TelemetryStatus:
    code: int


type TraceId = Annotated[str, Pattern(regex=r"^[0-9a-f]{32}$")]
type SpanId = Annotated[str, Pattern(regex=r"^[0-9a-f]{16}$")]


@final
@keyed(camel)
@record
class TelemetrySpan:
    name: str
    trace_id: TraceId
    span_id: SpanId
    parent_span_id: SpanId | None = None
    start_time_unix_nano: str
    end_time_unix_nano: str
    attributes: FrozenList[TelemetryAttribute]
    status: TelemetryStatus


@final
@record
class TelemetryScope:
    spans: FrozenList[TelemetrySpan]


@final
@keyed(camel)
@record
class TelemetryResource:
    resource: FrozenOrderedDict[str, FrozenList[TelemetryAttribute]]
    scope_spans: FrozenList[TelemetryScope]


@final
@keyed(camel)
@record
class TelemetryRequest:
    resource_spans: FrozenList[TelemetryResource]


def attribute_value(item: TelemetryAttribute) -> str:
    (text,) = item.value.values()
    return text


def attributes(span: TelemetrySpan) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (item.key, attribute_value(item)) for item in span.attributes
    )


def test_executed_checks_are_children_of_a_failed_run(work: Path) -> None:
    environment = FrozenOrderedDict.of({"HOME": str(work / "home")})
    found = run_fake(
        work,
        fake=(check("format"), check("lint", command=FAIL)),
        environment=environment,
    )
    (passed, failed, parent) = telemetry_lines(work / "home")
    assert found.status == 1
    assert (parent.name, parent.status.code) == ("run", 2)
    assert attributes(parent).get("outcome") == "failed"
    for child in (passed, failed):
        assert child.name == "check"
        assert child.parent_span_id == parent.span_id
        assert child.trace_id == parent.trace_id
        assert int(parent.start_time_unix_nano) <= int(
            child.start_time_unix_nano
        )
        assert int(child.end_time_unix_nano) <= int(parent.end_time_unix_nano)
    (format_result,) = found.of("format")
    assert attributes(passed) == FrozenOrderedDict.of({
        "language": "python",
        "check": "format",
        "scope": ".",
        "key": format_result.key,
        "outcome": "passed",
        "findings": "0",
    })
    assert attributes(failed).get("outcome") == "failed"
    error_status = 2
    assert failed.status.code == error_status


def test_recalled_and_declared_checks_emit_no_execution_span(
    work: Path,
) -> None:
    environment = FrozenOrderedDict.of({"HOME": str(work / "home")})
    declared = Check(
        name="declared", run=Verdict(status=Passed()), checkers=FrozenList()
    )
    checks = (check("lint"), declared)
    first = run_fake(work, fake=checks, environment=environment)
    second = run_fake(work, fake=checks, environment=environment)
    assert (first.status, second.status) == (0, 0)
    assert FrozenList(span.name for span in telemetry_lines(work / "home")) == (
        "check",
        "run",
        "run",
    )


def test_telemetry_storage_failure_does_not_prevent_verifying_a_pass(
    work: Path,
) -> None:
    home = work / "home"
    blocked = home / ".local/share/telemetry"
    write(blocked, text="file in place of the telemetry directory")
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    checks = (check("lint"),)
    completed = run_fake(work, fake=checks, environment=environment)
    blocked.unlink()
    proof = run_fake(
        work,
        fake=checks,
        selection=Selection(mode="verify"),
        environment=environment,
    )
    assert (completed.status, proof.status) == (0, 0)
    assert FrozenList(proof.statuses()) == (("lint", ".", "recorded"),)
    assert not blocked.exists()


def test_each_unaudited_execution_has_its_own_batch_span(
    work: Path,
) -> None:
    write_tested(work / "project")
    home = work / "home"
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    given = Spy[FrozenList[str]]()
    tests = case_check(given, failing=Spy[str]())
    first = run_fake(work, fake=(tests,), environment=environment)
    again = run_fake(work, fake=(tests,), environment=environment)
    assert (first.status, again.status) == (0, 0)
    actual, repeated = given.seen()
    assert repeated == actual
    assert actual == ("tests/test_a.py::test_f", "tests/test_b.py::test_g")
    (child, parent, retry, rerun) = telemetry_lines(home)
    assert (child.name, parent.name, retry.name, rerun.name) == (
        "check",
        "run",
        "check",
        "run",
    )
    assert (
        attributes(child).get("scope")
        == '["tests/test_a.py::test_f","tests/test_b.py::test_g"]'
    )
    expected = FrozenList(each.key for each in first.checks)
    observed = decode_json(
        attributes(child).get("key", ""), schema=FrozenList[str | None]
    )
    assert observed == expected


@defer
def split_on_timeout(
    _: Context,
    *,
    definitions: OrderedSequence[Definition],
) -> Verdict:
    match definitions:
        case [_, _, *_]:
            raise OverBudgetError(ended=FrozenList())
        case _:
            return Verdict(status=Passed())


def test_a_long_scoped_batch_without_timings_measures_each_unit(
    work: Path,
) -> None:
    write_tested(work / "project")
    recorded_tests(work / "project")
    elapsed = Spy[int]()

    def clock() -> float:
        return sum(elapsed.seen(), 0.0)

    @defer
    def mutated(
        _: Context,
        *,
        definitions: OrderedSequence[Definition],
    ) -> Verdict:
        match definitions:
            case [one]:
                elapsed.record(119 if one.scope == "lib.py::f" else 121)
            case _:
                elapsed.record(240)
        return Verdict(status=Passed())

    mutation = Check(
        name="mutation",
        run=PerDefinition(run=mutated),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py)),
        ),
    )
    begun = started(
        work,
        fake=FakeLanguage(declared=FrozenList((mutation,))),
        selection=MUTATE,
    )
    kept = replace(host(work), clock=clock)
    found = told(work, status=synced_run(begun, kept=kept))
    assert elapsed.seen() == (240, 119, 121)
    assert FrozenList(found.statuses()) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "failed"),
    )
    assert not recorded(work)
    again = told(work, status=synced_run(begun, kept=kept))
    assert FrozenList(again.statuses()) == (
        ("mutation", "lib.py::f", "passed"),
        ("mutation", "lib.py::g", "failed"),
    )
    assert elapsed.seen() == (240, 119, 121, 240, 119, 121)


def test_a_timed_out_batch_and_its_retries_each_have_a_span(work: Path) -> None:
    project = work / "project"
    write_tested(project)
    recorded_tests(project)
    mutation = Check(
        name="mutation",
        run=PerDefinition(run=split_on_timeout),
        checkers=FrozenList(),
        units=Units(
            grain=PerMutant(by="test", files=Matching(wanted=is_lib_py)),
        ),
    )
    home = work / "home"
    environment = FrozenOrderedDict.of({"HOME": str(home)})
    found = run_fake(
        work, fake=(mutation,), selection=MUTATE, environment=environment
    )
    (combined, first, last, parent) = telemetry_lines(home)
    assert found.status == 0
    assert parent.name == "run"
    assert attributes(combined).get("scope") == '["lib.py::f","lib.py::g"]'
    assert attributes(combined).get("outcome") == "failed"
    assert attributes(first).get("outcome") == "passed"
    assert attributes(last).get("outcome") == "passed"


def test_a_nested_parts_pass_cannot_cover_the_repository_root(
    work: Path,
) -> None:
    root = work / "project"
    write(
        root / "checks.toml", text='[[part]]\nlanguage = "python"\npath = "a"\n'
    )
    fake = FakeLanguage(
        declared=FrozenList(),
        made=FrozenList((partial(documented_check, name="parts"),)),
    )
    given = started(work, fake=fake)
    nested = replace(given, project=root / "a")
    passed = reported_run(work, begun=nested)
    assert passed.status == 0
    verified = replace(given, selection=Selection(mode="verify"))
    missing = reported_run(work, begun=verified)
    assert missing.status == 1
    failed = reported_run(work, begun=given)
    assert failed.status == 1
    (result,) = failed.of("parts")
    assert result.key != docs_keys(passed).get("parts")
    assert FrozenOrderedSet(
        str(hit.path) for hit in result.findings
    ) == FrozenOrderedSet(("app.py", "b/lib.py"))
    cached = reported_run(work, begun=nested)
    assert FrozenList(cached.statuses()) == (("parts", ".", "recorded"),)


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
    assert FrozenList(run_fake(work, fake=()).statuses()) == (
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
    assert FrozenList(verified.statuses()) == (
        ("played.raster", ".", "recorded"),
        ("played.vents", ".", "recorded"),
    )
    assert not calls(work)


@pytest.mark.parametrize("input_name", FrozenList(("tools/runner", "app.py")))
def test_case_keys_include_the_runner_and_shared_reads(
    work: Path,
    input_name: str,
) -> None:
    _ = played(work)
    assert run_fake(work, fake=()).status == 0
    assert calls(work) == ("tools/runner", "tools/runner")
    write(work / "project" / input_name, text="UPDATED = 1\n")
    assert FrozenList(run_fake(work, fake=()).statuses()) == (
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
    (remaining,) = run_fake(work, fake=()).checks
    assert (remaining.key, remaining.status) == (second.key, "recorded")
    assert not calls(work)


@pytest.mark.parametrize(
    "document",
    FrozenList((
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
    )),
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


@pytest.mark.parametrize("status", FrozenList((0, 1)))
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

    tools = replace(begun.tools, run=differences)
    observed = reported_run(work, begun=replace(begun, tools=tools))
    (failed,) = observed.checks
    assert failed.status == "failed"
    assert FrozenList(f.message for f in failed.findings) == (
        "vents differ",
        "raster differs",
    )
    assert not recorded(work)
    unproven = run_fake(work, fake=(), selection=Selection(mode="verify"))
    assert unproven.status != 0
    assert not calls(work)


@pytest.mark.parametrize("name", FrozenList(("runs.toml", "checks.toml")))
def test_a_changed_case_declaration_cannot_publish_a_pass(
    work: Path,
    name: str,
) -> None:
    write(played(work), text=FIRST_RUN)
    begun = started(work, fake=FakeLanguage(declared=FrozenList()))

    def editing(_: Invocation) -> Finished:
        appended("\n", path=work / "project" / name)
        return Finished(status=0)

    tools = replace(begun.tools, run=editing)
    report = reported_run(work, begun=replace(begun, tools=tools))
    assert report.status != 0
    assert any("case declaration" in error for error in report.run.errors)
    assert not recorded(work)


@pytest.mark.parametrize(
    "bad",
    FrozenList((
        'cases = "missing.toml"',
        'cases = "/outside.toml"',
        'cases = "../outside.toml"',
        'cases = "runs*.toml"',
        "cases = true",
        "cases = []",
        'cases = ""',
    )),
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
    (first,) = run_fake(work, fake=()).checks
    write(work / "project/a/lib.py", text="A = 42\n")
    (again,) = run_fake(work, fake=()).checks
    assert again.status == "passed"
    assert first.key != again.key
    assert calls(work) == ("tools/runner", "tools/runner")
