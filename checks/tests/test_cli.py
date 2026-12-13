from functools import partial
from pathlib import Path
from sys import executable
from time import sleep
from typing import Final
lazy from collections.abc import Sequence

import pytest
from standards_testkit.helpers import GIT, decode_json, entry
from standards_testkit.runner import FakeLanguage, loadable
from standards_testkit.shells import AT_PINS, cache_at, committed, faked, shell
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.values import Failed, Passed, Reason, Skipped, Verdict
from checks.cli import UNRATCHETED, commanded, ratchet
from checks.plan.declaration import (
    Check,
    Command,
    Context,
    Finished,
    Invocation,
    UnreadableError,
    Whole,
)
from checks.runtime.git import git
from checks.runtime.pool import PAUSE
from checks.runtime.process import SUBPROCESSES, run
from checks.runtime.stream import CheckLine, RunResult

TIDY: Final = "tidy\n"
FORMAT: Final = Check(
    name="format",
    run=Command(argv=FrozenList(("fmt", "--check"))),
    fix=Command(argv=FrozenList(("fmt",))),
    checkers=FrozenList(),
)
KNOWN: Final = FrozenOrderedDict({
    "python": partial(loadable, FakeLanguage(declared=FrozenList((FORMAT,))))
})


@pytest.mark.parametrize(
    "arguments",
    FrozenList((
        (),
        ("immutability", "a.py"),
        ("verify-plan", "emit", "0"),
        ("notes",),
    )),
)
def test_any_other_command_is_refused_with_the_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: Sequence[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _ = commanded(shell(tmp_path), given=arguments)
    assert exit_info.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert captured.err.startswith("usage: checks")


def test_module_exits_with_the_status(tmp_path: Path) -> None:
    _ = (tmp_path / "checks.toml").write_text("[[part]]\n", encoding="utf-8")
    done = run(executable, "-m", "checks", "verify", cwd=str(tmp_path))
    assert done.returncode == 2
    assert done.stderr.startswith("checks.toml: part 1")


def untidy(folder: Path) -> FrozenList[Path]:
    return FrozenList(
        path
        for path in sorted(folder.glob("*.txt"))
        if path.read_text(encoding="utf-8") != TIDY
    )


def formatter(invocation: Invocation) -> Finished:
    match invocation.argv:
        case ("git", *_):
            return SUBPROCESSES.run(invocation)
        case ("fmt", "--check"):
            return Finished(status=1 if untidy(Path(invocation.cwd)) else 0)
        case ("fmt",):
            for path in untidy(Path(invocation.cwd)):
                _ = path.write_text(TIDY, encoding="utf-8")
            return Finished(status=0)
        case _:
            return AT_PINS.run(invocation)


def notes_of(folder: Path) -> str:
    return git(GIT, "for-each-ref", "refs/notes", directory=str(folder)).stdout


def test_fix_writes_what_a_failing_format_wants_and_records_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    origin = str(tmp_path / "origin.git")
    project = tmp_path / "project"
    _ = git(GIT, "init", "-q", "--bare", origin, directory=str(tmp_path))
    _ = git(GIT, "init", "-q", str(project), directory=str(tmp_path))
    _ = git(GIT, "remote", "add", "origin", origin, directory=str(project))
    write(
        project,
        files=FrozenOrderedDict({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "."\n',
            "a.txt": "messy\n",
            "b.txt": TIDY,
        }),
    )
    environment = GIT | cache_at(tmp_path / "cache")
    given = shell(
        project, tools=faked(formatter), known=KNOWN, environment=environment
    )
    assert commanded(given, given=("run",)) == 1
    _ = capsys.readouterr()
    assert commanded(given, given=("fix",)) == 0
    assert capsys.readouterr().out == ".: format changed a.txt\n"
    assert not untidy(project)
    assert not notes_of(project)
    assert not notes_of(tmp_path / "origin.git")
    assert commanded(given, given=("run",)) == 0
    assert notes_of(tmp_path / "origin.git")


def unreadable(_: Context) -> Verdict:
    cause = UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "invalid start byte")
    raise UnreadableError(path="app.py", cause=cause)


def test_fix_reports_a_file_not_in_utf8_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "."\n'
        }),
    )
    read = Check(
        name="read",
        run=Whole(run=unreadable),
        fix=Whole(run=unreadable),
        checkers=FrozenList(),
    )
    known = FrozenOrderedDict({
        "python": partial(loadable, FakeLanguage(declared=FrozenList((read,))))
    })
    assert commanded(shell(tmp_path, known=known), given=("fix",)) == 1
    assert capsys.readouterr().out.startswith(
        ".: read failed: app.py is not UTF-8: "
    )


def counted_row(count: int) -> str:
    return entry("src/**", rule="tidy") + f"count = {count}\n"


@pytest.mark.parametrize(
    ("later", "status"), FrozenList(((5, 1), (3, 0), (2, 0)))
)
def test_verify_fails_a_count_that_rose_since_head_s_parent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], later: int, status: int
) -> None:
    _ = committed(
        tmp_path, files=FrozenOrderedDict({"exceptions.toml": counted_row(3)})
    )
    _ = committed(
        tmp_path,
        files=FrozenOrderedDict({"exceptions.toml": counted_row(later)}),
    )
    assert ratchet(shell(tmp_path)) == status
    assert ("raises `count` from 3 to 5" in capsys.readouterr().err) == bool(
        status
    )


def test_verify_without_head_s_parent_says_it_skipped_the_ratchet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = committed(
        tmp_path, files=FrozenOrderedDict({"exceptions.toml": counted_row(3)})
    )
    assert ratchet(shell(tmp_path)) == 0
    assert capsys.readouterr().err == UNRATCHETED


WAITS: Final = 300
PARTS: Final = FrozenList(("a", "b"))
LAST_RAN: Final = Skipped(reason=Reason(text="b ran"))


def met(context: Context) -> Verdict:
    folder = Path(context.project)
    (folder / "started").touch()
    (other,) = (name for name in PARTS if name != folder.name)
    started = folder.parent / other / "started"
    seen = any(started.exists() or sleep(PAUSE) for _ in range(WAITS))
    ended = LAST_RAN if folder.name == "b" else Passed()
    return Verdict(status=ended if seen else Failed())


def test_the_parts_slow_checks_run_at_once_and_report_in_part_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict({
            "checks.toml": "".join(
                f'[[part]]\nlanguage = "python"\npath = "{name}"\n'
                for name in PARTS
            ),
            **{f"{name}/app.py": "VALUE = 1\n" for name in PARTS},
        }),
    )
    tests = Check(name="test", run=Whole(run=met), checkers=FrozenList())
    known = FrozenOrderedDict({
        "python": partial(loadable, FakeLanguage(declared=FrozenList((tests,))))
    })
    given = shell(
        tmp_path, known=known, environment=cache_at(tmp_path / "cache")
    )
    assert commanded(given, given=("run",)) == 0
    slow = capsys.readouterr().out.splitlines()[-4:]
    assert FrozenList(
        decode_json(line, schema=CheckLine).status for line in slow[::2]
    ) == ("passed", "skipped")
    assert FrozenList(
        decode_json(line, schema=RunResult).status for line in slow[1::2]
    ) == ("passed", "passed")


def failing_b(context: Context) -> Verdict:
    failed = Path(context.project).name == "b"
    return Verdict(status=Failed() if failed else Passed())


def run_in_temp(tmp_path: Path, *, check: Check) -> int:
    write(
        tmp_path,
        files=FrozenOrderedDict({
            "checks.toml": "".join(
                f'[[part]]\nlanguage = "python"\npath = "{name}"\n'
                for name in PARTS
            ),
            **{f"{name}/app.py": "VALUE = 1\n" for name in PARTS},
        }),
    )
    known = FrozenOrderedDict({
        "python": partial(loadable, FakeLanguage(declared=FrozenList((check,))))
    })
    (tmp_path / "temp").mkdir()
    temp = FrozenOrderedDict({"TMPDIR": str(tmp_path / "temp")})
    environment = cache_at(tmp_path / "cache") | temp
    given = shell(tmp_path, known=known, environment=environment)
    return commanded(given, given=("run",))


def passing(context: Context) -> Verdict:
    temp = context.environment.get("TMPDIR", context.logs)
    for folder in (temp, context.logs):
        (Path(folder) / Path(context.project).name).touch()
    return Verdict(status=Passed())


def test_a_passing_run_leaves_nothing_in_the_temp_folder(
    tmp_path: Path,
) -> None:
    check = Check(name="test", run=Whole(run=passing), checkers=FrozenList())
    assert run_in_temp(tmp_path, check=check) == 0
    assert not any((tmp_path / "temp").iterdir())


def test_a_failing_run_keeps_only_the_failed_part_s_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    check = Check(name="test", run=Whole(run=failing_b), checkers=FrozenList())
    assert run_in_temp(tmp_path, check=check) == 1
    (root,) = (tmp_path / "temp").iterdir()
    (logs,) = root.iterdir()
    assert logs.name.startswith("b.")
    assert (logs / "test.log").is_file()
    assert str(root) in capsys.readouterr().err
