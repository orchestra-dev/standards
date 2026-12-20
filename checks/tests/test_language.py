from dataclasses import replace
from functools import partial
from importlib.metadata import EntryPoint
from pathlib import Path
from sys import executable
from typing import Final
lazy from collections.abc import Callable

import pytest
from standards_testkit.fakes import Spy
from standards_testkit.fixes import (
    assert_lines_name_the_fix,
    assert_names_the_fix,
)
from standards_testkit.helpers import GIT, PINS, STANDARDS, decode_json, pinned
from standards_testkit.runner import FakeLanguage, loadable, recorded_in
from standards_testkit.shells import AT_PINS, cache_at, faked, printed, shell
from standards_testkit.worktrees import tracked
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Result
from std.schema import Malformed

from checks.base.pin_files import NPM_MANIFEST
from checks.base.values import Failed, Reason, Skipped, Verdict
from checks.cli import every
from checks.plan.declaration import (
    NO_TOOLS,
    Check,
    Command,
    Finished,
    Invocation,
    Tools,
)
from checks.plan.tools import Tool, probe
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.git import git, resolved
from checks.runtime.installed_tools import (
    RUNTIME,
    installed,
    interpreter,
    standards,
    unpinned,
)
from checks.runtime.package import loaded
from checks.runtime.process import SUBPROCESSES
from checks.runtime.runner import unkept
from checks.runtime.stream import CheckLine, Indexing, RunResult
lazy from checks.base.sides import Language
lazy from checks.plan.selection import CommandMode
lazy from checks.runtime.package import Package

LANGUAGES: Final[FrozenList[Language]] = FrozenList((
    "python",
    "rust",
    "typescript",
))
STRYKER: Final = (
    "npm install -D @stryker-mutator/core@{} @stryker-mutator/vitest-runner@{}"
)
ABSENT: Final = FrozenList(("no-such-program-of-checks",))
ELAPSED: Final = (
    "checks run: 0.00s elapsed, within the 300s target (report only)\n"
)
TOOLS: Final = faked(AT_PINS.run, *ABSENT)
type Known = FrozenOrderedDict[str, Callable[[], Result[Package, Malformed]]]

KNOWN: Final[Known] = FrozenOrderedDict(
    (
        language,
        partial(
            loadable,
            FakeLanguage(declared=FrozenList(), language=language),
        ),
    )
    for language in LANGUAGES
)


def declared(*checks: Check) -> Known:
    fake = FakeLanguage(declared=FrozenList(checks), language="rust")
    return FrozenOrderedDict.of({"rust": partial(loadable, fake)})


def ran(
    project: Path,
    mode: CommandMode,
    *lines: str,
    tools: Tools = TOOLS,
    known: Known = KNOWN,
) -> int:
    part = ("[[part]]", 'language = "rust"', *lines)
    _ = (project / "checks.toml").write_text(
        "".join(f"{line}\n" for line in part),
        encoding="utf-8",
    )
    return every(
        shell(
            project,
            tools=tools,
            known=known,
            environment=FrozenOrderedDict.of({"UV_PYTHON": "unset"})
            | cache_at(project / ".cache"),
        ),
        mode=mode,
        given=FrozenList(),
    )


def test_an_entry_point_that_is_no_package_stops_the_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    point = EntryPoint(
        "rust",
        "checks.languages.metrics:SCC",
        "standards.languages",
    )
    known = FrozenOrderedDict.of({"rust": partial(loaded, point)})
    assert ran(tmp_path, "run", 'path = "."', known=known) == 2
    told = (
        ".: checks.languages.metrics:SCC is no language package; fix:"
        " register a Package under standards.languages\n"
    )
    assert capsys.readouterr().err.startswith(told)


def placed(invocation: Invocation) -> Finished:
    if invocation.argv != ("lint",):
        return AT_PINS.run(invocation)
    pinned = invocation.env.get("UV_PYTHON")
    return Finished(status=0, stdout=f"{invocation.cwd} {pinned}\n".encode())


def test_a_part_runs_the_checks_of_its_language(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    known = declared(
        Check(
            name="format",
            run=Verdict(status=Failed(reason=Reason(text="unasked"))),
            checkers=FrozenList(),
        ),
        Check(
            name="lint",
            run=Command(argv=FrozenList(("lint",))),
            checkers=FrozenList(),
        ),
        Check(
            name="types",
            run=Verdict(status=Skipped(reason=Reason(text="no uv.lock"))),
            checkers=FrozenList(),
        ),
    )
    (tmp_path / "part").mkdir()
    checks = 'checks = ["lint", "types"]'
    lines = ('path = "part"', checks)
    assert ran(tmp_path, "run", *lines, tools=faked(placed), known=known) == 0
    captured = capsys.readouterr()
    assert FrozenOrderedSet(
        captured.err.splitlines(keepends=True)
    ) == FrozenOrderedSet((unkept(tmp_path / "part"), ELAPSED))
    first, second, closing, last = captured.out.splitlines()
    assert decode_json(last, schema=RunResult).status == "passed"
    lint = decode_json(first, schema=CheckLine)
    assert (lint.language, lint.check, lint.status) == (
        "rust",
        "lint",
        "passed",
    )
    assert lint.logged is not None
    assert Path(lint.logged.log).read_text(encoding="utf-8") == (
        f"{(tmp_path / 'part').resolve()} {PINS.PYTHON}\n"
    )
    assert decode_json(second, schema=CheckLine).status == "skipped"
    assert decode_json(closing, schema=RunResult) == RunResult(
        status="passed",
        errors=FrozenList(),
        logs=str(Path(lint.logged.log).parent),
        indexing=Indexing(),
    )


def test_a_failed_fast_check_stops_the_run_before_any_test(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    known = declared(
        Check(name="test", run=Command(argv=ABSENT), checkers=FrozenList()),
        Check(name="mutation", run=Command(argv=ABSENT), checkers=FrozenList()),
        Check(
            name="rules",
            run=Verdict(
                status=Failed(reason=Reason(text="a finding", fix="fix it")),
            ),
            checkers=FrozenList(),
        ),
    )
    assert ran(tmp_path, "run", 'path = "."', known=known) == 1
    first, last = capsys.readouterr().out.splitlines()
    assert decode_json(first, schema=CheckLine).check == "rules"
    assert decode_json(last, schema=RunResult).status == "failed"


def test_run_fails_a_missing_tool_and_verify_names_the_check(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    known = declared(
        Check(name="lint", run=Command(argv=ABSENT), checkers=FrozenList()),
    )
    _ = git(GIT, "init", "-q", directory=str(tmp_path))
    _ = git(
        GIT,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "first",
        directory=str(tmp_path),
    )
    assert ran(tmp_path, "run", 'path = "."', known=known) == 1
    failed, _ = capsys.readouterr().out.splitlines()
    assert decode_json(failed, schema=CheckLine).status == "failed"
    assert ran(tmp_path, "verify", 'path = "."', known=known) == 1
    told = capsys.readouterr().err
    assert "rust lint: 1 subjects unproven, first ." in told
    assert_names_the_fix(told)
    gone = ('path = "."', 'checks = ["gone"]')
    assert ran(tmp_path, "run", *gone, known=known) == 2
    (closing,) = capsys.readouterr().out.splitlines()
    assert_lines_name_the_fix(decode_json(closing, schema=RunResult).errors)


def counting() -> tuple[Tools, Spy[FrozenList[str]]]:
    seen = Spy[FrozenList[str]]()

    def counted(invocation: Invocation) -> Finished:
        program, *_ = invocation.argv
        if program != "git":
            return placed(invocation)
        seen.record(invocation.argv)
        return SUBPROCESSES.run(invocation)

    return faked(counted), seen


def test_a_run_of_many_parts_shares_the_outcomes_of_each(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    origin = str(tmp_path / "origin.git")
    _ = git(GIT, "init", "-q", "--bare", origin, directory=str(tmp_path))
    project = tmp_path / "project"
    _ = git(GIT, "init", "-q", str(project), directory=str(tmp_path))
    _ = git(GIT, "remote", "add", "origin", origin, directory=str(project))
    for path in ("a", "b"):
        (project / path).mkdir()
        _ = (project / path / "lib.rs").write_text(path, encoding="utf-8")
    part = '[[part]]\nlanguage = "rust"\npath = "{}"\n'
    _ = (project / "checks.toml").write_text(
        part.format("a") + part.format("b"),
        encoding="utf-8",
    )
    tracked(project)
    known = declared(
        Check(
            name="lint",
            run=Command(argv=FrozenList(("lint",))),
            checkers=FrozenList(),
        ),
    )
    tools, seen = counting()
    assert (
        every(
            shell(
                project,
                tools=tools,
                known=known,
                environment=GIT | cache_at(tmp_path / "cache"),
            ),
            mode="run",
            given=FrozenList(),
        )
        == 0
    )
    assert not seen.seen()
    assert capsys.readouterr().err == ELAPSED
    assert recorded_in(Path(origin)) == ("passed", "passed")


def test_the_pinned_python_is_found_through_uv(tmp_path: Path) -> None:
    link = tmp_path / "bin/python3"
    link.parent.mkdir()
    link.symlink_to(Path(executable))
    seen = Spy[FrozenList[str]]()

    def finding(invocation: Invocation) -> Finished:
        seen.record(invocation.argv)
        return Finished(status=0, stdout=f"{link}\n".encode())

    pins = PINS
    found = interpreter(shell(tmp_path, tools=faked(finding)), pins=pins)
    assert found == str(Path(executable).resolve().parent)
    assert seen.seen() == (
        ("uv", "python", "find", "--no-project", pins.PYTHON),
    )


@pytest.mark.parametrize(
    "tools",
    FrozenList((
        faked(printed("no such python", status=2)),
        faked(printed()),
        NO_TOOLS,
    )),
)
def test_a_pinned_python_uv_does_not_find_is_none(
    tmp_path: Path,
    tools: Tools,
) -> None:
    assert interpreter(shell(tmp_path, tools=tools), pins=PINS) is None


OLD: Final = faked(printed("uv 0.0.1 (old)\nmore\n"))


def test_a_version_mismatch_names_the_tool_the_pin_and_the_install_command(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pin = PINS.UV
    assert ran(tmp_path, "run", 'path = "."', tools=OLD) == 2
    told = (
        f".: uv 0.0.1 (old) is not UV={pin} from {STANDARDS / 'pyproject.toml'};"
        f" install it with: uv self update {pin}\n"
    )
    assert capsys.readouterr().err.startswith(told)


def test_verifying_checks_no_installed_tool_against_its_pin(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = ran(tmp_path, "verify", 'path = "."', tools=OLD)
    assert "is not UV=" not in capsys.readouterr().err


def pinned_python(invocation: Invocation) -> Finished:
    return Finished(
        status=0,
        stdout=invocation.env.get("UV_PYTHON", "").encode(),
    )


def test_the_probes_run_with_uv_python_at_the_pin(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pins = PINS
    tools = faked(pinned_python)
    assert ran(tmp_path, "run", 'path = "."', tools=tools) == 2
    assert capsys.readouterr().err.startswith(f".: {pins.PYTHON} is not UV=")


def test_python_version_without_python_stops_the_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _ = (tmp_path / "checks.toml").write_text(
        '[[part]]\nlanguage = "rust"\npath = "."\n',
        encoding="utf-8",
    )
    assert (
        every(
            replace(shell(tmp_path, known=KNOWN), home=home),
            mode="run",
            given=FrozenList(),
        )
        == 2
    )
    told = capsys.readouterr().err
    assert told.startswith(
        "checks run: [Errno 2] No such file or directory:",
    )
    assert ".python-version" in told
    assert_names_the_fix(told)


def test_the_standards_are_the_folder_holding_python_version() -> None:
    assert standards() == STANDARDS


def test_a_probe_gives_the_first_line_the_tool_prints(tmp_path: Path) -> None:
    tool = shell(tmp_path, tools=faked(printed("tool 1.2.3\nbuilt today\n")))
    assert installed(tool, argv=("tool",)) == "tool 1.2.3"
    assert not installed(
        shell(tmp_path, tools=faked(printed())),
        argv=("tool",),
    )


def test_a_tool_that_cannot_start_or_fails_is_not_installed(
    tmp_path: Path,
) -> None:
    assert installed(shell(tmp_path, tools=NO_TOOLS), argv=ABSENT) is None
    failing = faked(printed("error: no such command", status=101))
    assert installed(shell(tmp_path, tools=failing), argv=("tool",)) is None


def versioned(invocation: Invocation) -> Finished:
    printed = FrozenOrderedDict.of({
        "python": "Python 3.15.2",
        "node": "v22.0.0",
        "uv": "uv 0.1.0",
    })
    program, *_ = invocation.argv
    found = printed.get(program)
    return (
        Finished(status=0, stdout=found.encode())
        if found
        else Finished(status=NOT_STARTED)
    )


def test_the_first_tool_missing_or_off_its_pin_is_reported(
    tmp_path: Path,
) -> None:
    pins = pinned(
        FrozenOrderedDict.of({
            "PYTHON": "3.15.2",
            "UV": "0.13.8",
            "NODE": "26.13.1",
        }),
    )
    tools = FrozenList((
        Tool(pin="UV", version=ABSENT, install="install uv"),
        Tool(
            pin="PYTHON",
            version=FrozenList(("python",)),
            install="install python {}",
        ),
        Tool(
            pin="NODE",
            version=FrozenList(("node",)),
            install="install node {}",
        ),
        Tool(pin="UV", version=FrozenList(("uv",)), install="install uv {}"),
    ))
    given = shell(tmp_path, tools=faked(versioned))
    home = Path("standards")
    source = home / "pyproject.toml"
    assert unpinned(given, tools=tools[1:2], pins=pins, home=home) is None
    assert unpinned(given, tools=tools, pins=pins, home=home) == (
        f"nothing is not UV=0.13.8 from {source}; install it with: install uv"
    )
    assert unpinned(given, tools=tools[1:], pins=pins, home=home) == (
        f"v22.0.0 is not NODE=26.13.1 from {home / NPM_MANIFEST}; install it"
        " with: install node 26.13.1"
    )


def test_a_probe_runs_with_the_pin_in_place_of_its_placeholder() -> None:
    pins = pinned(FrozenOrderedDict.of({"RUST": "nightly-2026-11-25"}))
    tool = Tool(
        pin="RUST",
        version=FrozenList(("rustup", "which", "{}")),
        install="install",
    )
    assert FrozenList(probe(tool, pins=pins)) == (
        "rustup",
        "which",
        "nightly-2026-11-25",
    )


def test_a_revision_resolves_to_its_commit(tmp_path: Path) -> None:
    directory = str(tmp_path)
    _ = git(GIT, "init", "-q", directory=directory)
    assert resolved(tmp_path, revision="HEAD") is None
    _ = git(
        GIT,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "first",
        directory=directory,
    )
    head = git(GIT, "rev-parse", "HEAD", directory=directory).stdout.strip()
    assert resolved(tmp_path, revision="HEAD") == head
    assert resolved(tmp_path, revision=head[:12]) == head
    assert resolved(tmp_path, revision="HEAD^{tree}") is None
    assert resolved(tmp_path, revision="--all") is None


def test_every_runtime_tool_names_a_pin() -> None:
    assert all(PINS.version(tool.pin) for tool in RUNTIME)
    assert all(tool.version and tool.install for tool in RUNTIME)


def test_the_runtime_names_the_command_that_installs_each_tool() -> None:
    assert FrozenList(tool.install for tool in RUNTIME) == (
        "uv self update {}",
        "uv python install {}",
    )


def test_the_runtime_probes_each_tool_for_its_version() -> None:
    assert FrozenList(tool.version for tool in RUNTIME) == (
        ("uv", "--version"),
        ("uv", "run", "--no-project", "-q", "python", "-V"),
    )
