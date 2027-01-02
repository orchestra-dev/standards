from os import pathsep
from typing import Final
lazy from pathlib import Path

import pygit2
import pytest
from checks.base.values import Failed, Passed, Verdict
from checks.plan.declaration import (
    Check,
    Command,
    Context,
    Finished,
    Invocation,
    ProgramLookup,
)
from checks.plan.selection import Selection
from checks.runtime.git import worktree
from librarian.shell import application
from std import blocking, runtime
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.result import raised, value

from standards_testkit.fakes import ABSENT, PASS, check, installed
from standards_testkit.helpers import GIT, PINS, ok
from standards_testkit.runner import (
    FakeLanguage,
    appended,
    batch,
    calls,
    copied,
    entered,
    fake_tools,
    gone,
    host,
    indexed,
    packaged,
    read,
    record_calls,
    recorded,
    run_fake,
    started,
    write,
)

FAIL: Final = Command(argv=FrozenList("fail"))


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return indexed(tmp_path_factory.mktemp("indexed"))


@pytest.fixture
def work(tmp_path: Path, template: Path) -> Path:
    return copied(template, to=tmp_path)


def given(work: Path) -> Context:
    return Context(
        project=work / "project",
        standards=work / "home",
        pins=PINS,
        snapshot=worktree(work / "project"),
        logs=work / "logs",
    )


def made(context: Context) -> Check:
    return check(f"made-{len(context.pins.versions())}")


def test_a_copied_checkout_holds_a_home_and_an_indexed_committed_project(
    work: Path,
    tmp_path: Path,
) -> None:
    assert work == tmp_path
    assert pygit2.Repository(str(work / "home")).is_empty
    project = pygit2.Repository(str(work / "project"))
    assert project.head.peel(pygit2.Commit).message == "fixture"
    assert (work / "project/.git/librarian").is_dir()
    assert read(work / "home/.python-version") == "3.15.2\n"
    assert read(work / "project/app.py") == "VALUE = 1\n"
    assert read(work / "project/a/lib.py") == "A = 1\n"
    assert read(work / "project/b/lib.py") == "B = 1\n"
    assert (work / "logs").is_dir()


def test_a_fake_language_declares_its_checks_and_names_its_folders(
    work: Path,
) -> None:
    fake = FakeLanguage(
        declared=FrozenList(check("lint")),
        folders=FrozenList("a", "b"),
        chain="chain",
        made=FrozenList(made),
    )
    context = given(work)
    assert ok(fake.tools("home", project="project")) == ()
    assert fake.unready("home", pins=PINS) is None
    assert fake.toolchain(context) == f"chain with {len(PINS.versions())} pins"
    assert (
        FakeLanguage(declared=FrozenList()).toolchain(context)
        == f"toolchain with {len(PINS.versions())} pins"
    )
    assert [
        found.name for found in value(fake.checks(context) > runtime.run)
    ] == [
        "lint",
        f"made-{len(PINS.versions())}",
    ]
    assert fake.packages(context) == ("a", "b")


def test_a_package_of_a_fake_language_runs_its_language_on_it() -> None:
    fake = FakeLanguage(declared=FrozenList(), language="rust")
    package = packaged(fake)
    assert package.language == "rust"
    assert (package.tools, package.checks, package.unready) == (
        fake.tools,
        fake.checks,
        fake.unready,
    )
    assert (package.toolchain, package.packages) == (
        fake.toolchain,
        fake.packages,
    )


def test_a_run_starts_on_the_checkout(work: Path) -> None:
    fake = FakeLanguage(declared=FrozenList())
    begun = started(work, fake=fake)
    assert begun.package == packaged(fake)
    assert begun.selection == Selection()
    assert (begun.project, begun.home) == (
        work / "project",
        work / "home",
    )
    assert (begun.pins, begun.logs) == (PINS, work / "logs")
    assert begun.environment == FrozenOrderedDict.of({
        "PATH": "/usr/bin",
        "XDG_CACHE_HOME": str(work / "cache"),
    })
    chosen = Selection(mode="verify")
    assert (
        started(
            work,
            fake=fake,
            selection=chosen,
            environment=FrozenOrderedDict.of({"LANG": "sv"}),
        ).selection
        == chosen
    )
    assert (
        started(
            work,
            fake=fake,
            environment=FrozenOrderedDict.of({"LANG": "sv"}),
        ).environment.get("LANG")
        == "sv"
    )


def invocation(work: Path, *argv: str, **env: str) -> Invocation:
    return Invocation(
        argv=FrozenList.of(argv),
        cwd=str(work / "project"),
        env=FrozenOrderedDict.of(env),
    )


def test_the_fake_tools_print_the_command_and_its_first_path(
    work: Path,
) -> None:
    tools = fake_tools(work / "logs")
    paths = f"/first{pathsep}/second"
    passed = invocation(work, "pass", "--quiet", PATH=paths, EXTRA="more")
    assert value(tools.run(passed) > runtime.run) == Finished(
        status=0,
        stdout=b"pass --quiet\n/first\nmore\n",
    )
    assert value(tools.run(invocation(work, "fail")) > runtime.run) == Finished(
        status=1,
        stdout=b"fail\n\n\n",
    )
    assert (
        value(
            tools.run(invocation(work, "edit", "app.py")) > runtime.run
        ).status
        == 0
    )
    assert read(work / "project/app.py") == "VALUE = 1\n# edited\n"
    assert calls(work) == ("pass", "fail", "edit")
    assert calls(work) == ()
    assert tools.locate is installed


def test_an_absent_program_is_the_only_one_not_installed() -> None:
    assert not installed(
        ProgramLookup(program=ABSENT, environment=FrozenOrderedDict()),
    )
    assert installed(
        ProgramLookup(program="pass", environment=FrozenOrderedDict()),
    )


def test_a_host_tells_on_a_ticking_clock(work: Path) -> None:
    ran = host(work)
    assert ran.interpreter == "/pinned/bin"
    assert (ran.clock(), ran.clock()) == (0.0, 1.0)
    _ = ran.write("out\n")
    _ = ran.tell("err\n")
    assert gone(work / "stdout") == "out\n"
    assert gone(work / "stderr") == "err\n"
    assert not gone(work / "stdout")


def test_appending_keeps_what_the_file_held(tmp_path: Path) -> None:
    write(tmp_path / "a/b.txt", text="one\n")
    appended("two\n", path=tmp_path / "a/b.txt")
    assert read(tmp_path / "a/b.txt") == "one\ntwo\n"


def test_a_fake_run_tells_each_check_and_records_the_passes(work: Path) -> None:
    found = run_fake(work, fake=(check("lint"), check("bad", command=FAIL)))
    assert FrozenList.of(found.statuses()) == (
        ("lint", ".", "passed"),
        ("bad", ".", "failed"),
    )
    [lint] = found.of("lint")
    assert lint.logged is not None
    assert lint.logged.log == str(work / "logs/lint.log")
    assert FrozenList.of(found.of("other")) == ()
    assert (found.status, found.run.status) == (1, "failed")
    assert not found.stderr
    assert recorded(work) == ("passed",)
    assert calls(work) == ("pass", "fail")
    assert not (work / "stdout").exists()


def test_a_fake_run_takes_a_language_a_selection_and_the_environment(
    work: Path,
) -> None:
    fake = FakeLanguage(declared=FrozenList(check("lint")), language="rust")
    found = run_fake(
        work,
        fake=fake,
        selection=Selection(),
        environment=FrozenOrderedDict.of({"EXTRA": "given"}),
    )
    assert FrozenList.of(found.statuses()) == (("lint", ".", "passed"),)
    assert read(work / "logs/lint.log") == "pass\n/usr/bin\ngiven\n"
    assert recorded(work) == ("passed",)
    again = run_fake(work, fake=fake, selection=Selection(mode="verify"))
    assert FrozenList.of(again.statuses()) == (("lint", ".", "recorded"),)


def test_checks_run_over_the_project() -> None:
    assert check("lint") == Check(name="lint", run=PASS, checkers=FrozenList())
    assert check("bad", command=FAIL).run == FAIL

    @blocking.step
    def step(_context: Context, *, selected: OrderedSequence[str]) -> Verdict:
        return Verdict(status=Passed() if selected else Failed())

    assert batch("test", step=step) == Check(
        name="test",
        run=step,
        checkers=FrozenList(),
    )


def test_a_run_told_on_stderr_names_each_check_without_a_pass(
    work: Path,
) -> None:
    found = run_fake(
        work,
        fake=(check("lint"),),
        selection=Selection(mode="verify"),
    )
    assert FrozenList.of(found.missing()) == ("python lint",)


def test_recorded_functions_use_their_declared_positions(work: Path) -> None:
    project = work / "project"
    path = project / "app.py"
    write(path, text="def first(): pass\n\ndef second(): pass\n")
    opening = application.Librarian.at(project, environment=GIT)
    library = raised(opening > runtime.run(core_limit=1))
    assert library is not None
    entering = entered(library, path=path, name="second")
    code = raised(entering > runtime.run(core_limit=1))
    assert (code.co_filename, code.co_name, code.co_firstlineno) == (
        str(path),
        "second",
        3,
    )
    missing = entered(library, path=path, name="missing")
    with pytest.raises(ValueError, match=r"app\.py::missing"):
        _ = raised(missing > runtime.run(core_limit=1))


def test_recordings_require_a_checkout_and_at_least_one_case(
    work: Path,
) -> None:
    with pytest.raises(ValueError, match="no checkout"):
        raised(record_calls(work, traces=()) > runtime.run(core_limit=1))
    with pytest.raises(ValueError, match="at least one case"):
        recording = record_calls(work / "project", traces=())
        raised(recording > runtime.run(core_limit=1))
