from functools import partial
from pathlib import Path
from typing import Final

import pygit2
import pytest
from checks.base.values import Failed, Reason, Skipped, Verdict
from checks.cli import every, phased, report_total
from checks.plan.declaration import (
    Check,
    Command,
    Finished,
    Invocation,
    Tools,
)
from checks.plan.host import Shell
from checks.plan.stream import CheckLine, Indexing, RunResult
from checks.plan.verdicts import NOT_STARTED
from standards_testkit.fakes import Spy
from standards_testkit.fixes import (
    assert_lines_name_the_fix,
    assert_names_the_fix,
)
from standards_testkit.helpers import GIT, PINS, STANDARDS, decode_json
from standards_testkit.runner import (
    FakeLanguage,
    Loaders,
    committed,
    loadable,
    recorded_in,
)
from standards_testkit.shells import (
    PINNED,
    cache_at,
    faked,
    printed,
    shell,
)
from standards_testkit.worktrees import tracked, with_origin
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, to
from std.result import Err
from std.schema import Malformed
lazy from checks.base.sides import Language
lazy from checks.plan.selection import CommandMode

from tests.telemetry_data import MetricRequest, attributes

LANGUAGES: Final[FrozenList[Language]] = FrozenList((
    "python",
    "rust",
    "typescript",
))
ABSENT: Final = FrozenList(("no-such-program-of-checks",))
TOOLS: Final = faked(PINNED, *ABSENT)


KNOWN: Final[Loaders] = FrozenOrderedDict(
    (
        language,
        partial(
            loadable,
            FakeLanguage(declared=FrozenList(), language=language),
        ),
    )
    for language in LANGUAGES
)


def declared(*checks: Check) -> Loaders:
    fake = FakeLanguage(declared=FrozenList(checks), language="rust")
    return FrozenOrderedDict.of({"rust": partial(loadable, fake)})


def ran(
    project: Path,
    mode: CommandMode,
    *lines: str,
    tools: Tools = TOOLS,
    known: Loaders = KNOWN,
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
    def rejected() -> Err[Malformed]:
        return Err(Malformed(message="invalid rust language package"))

    known: Loaders = FrozenOrderedDict((("rust", rejected),))
    assert ran(tmp_path, "run", 'path = "."', known=known) == 2
    told = ".: invalid rust language package\n"
    assert capsys.readouterr().err.startswith(told)


def placed(invocation: Invocation) -> Finished:
    if invocation.argv != ("lint",):
        return PINNED(invocation)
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
    ) == FrozenOrderedSet((
        (
            f"librarian has no store for {tmp_path / 'part'}, so every check runs and no"
            " pass is recorded; fix: run the checks in a Git checkout with"
            " librarian installed\n"
        ),
    ))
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
    _ = pygit2.init_repository(str(tmp_path))
    committed(tmp_path)
    assert ran(tmp_path, "run", 'path = "."', known=known) == 1
    failed, _ = capsys.readouterr().out.splitlines()
    assert decode_json(failed, schema=CheckLine).status == "failed"
    assert ran(tmp_path, "verify", 'path = "."', known=known) == 1
    told = capsys.readouterr().err
    assert "rust lint: 1 subjects unproven, first ." in told
    assert_names_the_fix(told)
    gone = ('path = "."', 'checks = ["gone"]')
    assert ran(tmp_path, "run", *gone, known=known) == 2
    [closing] = capsys.readouterr().out.splitlines()
    assert_lines_name_the_fix(decode_json(closing, schema=RunResult).errors)


def counting() -> tuple[Tools, Spy[FrozenList[str]]]:
    seen = Spy[FrozenList[str]]()

    def counted(invocation: Invocation) -> Finished:
        program, *_ = invocation.argv
        if program != "git":
            return placed(invocation)
        seen.record(invocation.argv)
        return Finished(status=NOT_STARTED)

    return faked(counted), seen


def test_a_run_of_many_parts_keeps_uncontrolled_outcomes_private(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    origin = with_origin(project)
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
    assert not capsys.readouterr().err
    assert not recorded_in(origin)
    assert not recorded_in(project)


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
    given = amend(shell(tmp_path, known=KNOWN), to(Shell, home=home))
    assert (
        every(
            given,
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


def test_elapsed_time_includes_failed_commands_and_preserves_precision(
    work: Path,
) -> None:
    home = work / "home"
    given = shell(
        work / "project", environment=FrozenOrderedDict.of({"HOME": str(home)})
    )
    report_total(given, mode="run", started=-1.125, status=1, scope="full")
    target = home / ".local/share/telemetry/standards"
    [path] = target.glob("metrics-*.jsonl")
    request = decode_json(
        path.read_text(encoding="utf-8"), schema=MetricRequest
    )
    [resource] = request.resource_metrics
    [scope] = resource.scope_metrics
    [reading] = scope.metrics
    assert reading.name == "checks.elapsed"
    [point] = reading.gauge.data_points
    assert point.as_double == pytest.approx(1.125)
    assert attributes(point) == FrozenOrderedDict.of({
        "repo": "project",
        "scope": "full",
        "mode": "run",
        "outcome": "failed",
    })


def test_a_phase_reports_its_seconds_and_returns_the_work(work: Path) -> None:
    home = work / "home"
    given = shell(
        work / "project", environment=FrozenOrderedDict.of({"HOME": str(home)})
    )
    expected = 7

    def work_done() -> int:
        return expected

    assert (
        phased(work_done, shell=given, mode="verify", name="index") == expected
    )
    target = home / ".local/share/telemetry/standards"
    [path] = target.glob("metrics-*.jsonl")
    request = decode_json(
        path.read_text(encoding="utf-8"), schema=MetricRequest
    )
    [resource] = request.resource_metrics
    [scope] = resource.scope_metrics
    [reading] = scope.metrics
    assert reading.name == "checks.phase"
    [point] = reading.gauge.data_points
    assert point.as_double is not None
    assert point.as_double >= 0
    assert attributes(point) == FrozenOrderedDict.of({
        "repo": "project",
        "mode": "verify",
        "phase": "index",
    })
