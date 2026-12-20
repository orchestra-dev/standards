from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from sys import executable
from time import sleep
from typing import Final, Literal, Unpack
lazy from collections.abc import Iterable, Iterator

import pytest
from standards_testkit.helpers import GIT, decode_json, entry
from standards_testkit.runner import FakeLanguage, loadable, packaged
from standards_testkit.shells import AT_PINS, cache_at, committed, faked, shell
from standards_testkit.worktrees import write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.result import Err, Ok

from checks.base.values import Failed, Passed, Reason, Skipped, Verdict
from checks.cli import UNRATCHETED, commanded, ratchet
from checks.languages.judging import PARENT, readable, undecoded
from checks.languages.metrics import SCC
from checks.plan.declaration import (
    Check,
    Command,
    Context,
    Finished,
    Invocation,
    Whole,
)
from checks.plan.tools import Tool
from checks.runtime.git import git
from checks.runtime.pool import PAUSE
from checks.runtime.process import SUBPROCESSES, run
from checks.runtime.runner import defer
from checks.runtime.stream import CheckLine, RunResult
lazy from checks.runtime.package import Project

TIDY: Final = "tidy\n"
FORMAT: Final = Check(
    name="format",
    run=Command(argv=FrozenList(("fmt", "--check"))),
    fix=Command(argv=FrozenList(("fmt",))),
    checkers=FrozenList(),
)
KNOWN: Final = FrozenOrderedDict.of({
    "python": partial(loadable, FakeLanguage(declared=FrozenList((FORMAT,)))),
})


@pytest.mark.parametrize(
    "arguments",
    FrozenList((
        (),
        ("immutability", "a.py"),
        ("verify-plan", "emit", "0"),
        ("notes",),
        ("verify", "--reuse-proof", "--publish-proof"),
        ("run", "--stat"),
        ("generate", "unknown"),
        ("explore", "checks"),
        ("explore", "--seconds", "none", "checks", "tests"),
    )),
)
def test_any_other_command_is_refused_with_the_usage(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: Iterable[str],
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


def untidy(folder: Path) -> Iterator[Path]:
    return (
        path
        for path in sorted(folder.glob("*.txt"))
        if path.read_text(encoding="utf-8") != TIDY
    )


def formatter(invocation: Invocation) -> Finished:
    match invocation.argv:
        case ("git", *_):
            return SUBPROCESSES.run(invocation)
        case ("fmt", "--check"):
            return Finished(
                status=1
                if next(untidy(Path(invocation.cwd)), None) is not None
                else 0
            )
        case ("fmt",):
            for path in untidy(Path(invocation.cwd)):
                _ = path.write_text(TIDY, encoding="utf-8")
            return Finished(status=0)
        case _:
            return AT_PINS.run(invocation)


def notes_of(folder: Path) -> str:
    return git(GIT, "for-each-ref", "refs/notes", directory=str(folder)).stdout


def test_fix_writes_what_a_failing_format_wants_and_records_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    origin = str(tmp_path / "origin.git")
    project = tmp_path / "project"
    _ = git(GIT, "init", "-q", "--bare", origin, directory=str(tmp_path))
    _ = git(GIT, "init", "-q", str(project), directory=str(tmp_path))
    _ = git(GIT, "remote", "add", "origin", origin, directory=str(project))
    write(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "."\n',
            "a.txt": "messy\n",
            "b.txt": TIDY,
        }),
    )
    environment = GIT | cache_at(tmp_path / "cache")
    given = shell(
        project,
        tools=faked(formatter),
        known=KNOWN,
        environment=environment,
    )
    assert commanded(given, given=("run",)) == 1
    _ = capsys.readouterr()
    assert commanded(given, given=("fix",)) == 0
    assert capsys.readouterr().out == ".: format changed a.txt\n"
    assert not FrozenList(untidy(project))
    assert not notes_of(project)
    assert not notes_of(tmp_path / "origin.git")
    assert commanded(given, given=("run",)) == 0
    assert notes_of(tmp_path / "origin.git")


@defer
def unreadable(context: Context) -> Verdict:
    match readable(context.project, path=PurePosixPath("app.py")):
        case Err(error):
            return undecoded(context, check="read", error=error)
        case _:
            return Verdict(status=Passed())


def test_fix_reports_a_file_not_in_utf8_naming_it(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = (tmp_path / "app.py").write_bytes(b"\xe9")
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "."\n',
        }),
    )
    read = Check(
        name="read",
        run=Whole(run=unreadable),
        fix=Whole(run=unreadable),
        checkers=FrozenList(),
    )
    known = FrozenOrderedDict.of({
        "python": partial(loadable, FakeLanguage(declared=FrozenList((read,)))),
    })
    assert commanded(shell(tmp_path, known=known), given=("fix",)) == 1
    assert capsys.readouterr().out.startswith(
        ".: read failed: app.py is not UTF-8: ",
    )


def counted_row(count: int) -> str:
    return entry("src/**", rule="tidy") + f"count = {count}\n"


@pytest.mark.parametrize(
    ("later", "status"),
    FrozenList(((5, 1), (3, 0), (2, 0))),
)
def test_verify_fails_a_count_that_rose_since_head_s_parent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    later: int,
    status: int,
) -> None:
    _ = committed(
        tmp_path,
        files=FrozenOrderedDict.of({"exceptions.toml": counted_row(3)}),
    )
    _ = committed(
        tmp_path,
        files=FrozenOrderedDict.of({"exceptions.toml": counted_row(later)}),
    )
    assert ratchet(shell(tmp_path)) == status
    assert ("raises `count` from 3 to 5" in capsys.readouterr().err) == bool(
        status,
    )


@pytest.mark.parametrize("revision", FrozenList((PARENT, "worktree")))
def test_ratchet_reports_invalid_utf8(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    revision: Literal["HEAD^1", "worktree"],
) -> None:
    path = tmp_path / "exceptions.toml"
    valid = counted_row(3)
    _ = committed(tmp_path, files=FrozenOrderedDict.of({path.name: valid}))
    if revision == "worktree":
        _ = committed(
            tmp_path, files=FrozenOrderedDict.of({path.name: counted_row(2)})
        )
    _ = path.write_bytes(b"# \xff\n")
    if revision == PARENT:
        assert (
            git(
                GIT, "commit", "-qam", "invalid bytes", directory=str(tmp_path)
            ).returncode
            == 0
        )
        _ = committed(tmp_path, files=FrozenOrderedDict.of({path.name: valid}))
    assert ratchet(shell(tmp_path)) == 1
    assert (
        capsys.readouterr().err
        == "exceptions.toml is not UTF-8: invalid start byte at byte 2\n"
    )


def test_verify_without_head_s_parent_says_it_skipped_the_ratchet(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = committed(
        tmp_path,
        files=FrozenOrderedDict.of({"exceptions.toml": counted_row(3)}),
    )
    assert ratchet(shell(tmp_path)) == 0
    assert capsys.readouterr().err == UNRATCHETED


WAITS: Final = 300
PARTS: Final = FrozenList(("a", "b"))
LAST_RAN: Final = Skipped(reason=Reason(text="b ran"))


@defer
def met(context: Context) -> Verdict:
    folder = context.project
    (folder / "started").touch()
    (other,) = (name for name in PARTS if name != folder.name)
    started = folder.parent / other / "started"
    seen = any(started.exists() or sleep(PAUSE) for _ in range(WAITS))
    ended = LAST_RAN if folder.name == "b" else Passed()
    return Verdict(status=ended if seen else Failed())


def test_the_parts_slow_checks_run_at_once_and_report_in_part_order(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": "".join(
                f'[[part]]\nlanguage = "python"\npath = "{name}"\n'
                for name in PARTS
            ),
            **{f"{name}/app.py": "VALUE = 1\n" for name in PARTS},
        }),
    )
    tests = Check(name="test", run=Whole(run=met), checkers=FrozenList())
    known = FrozenOrderedDict.of({
        "python": partial(
            loadable,
            FakeLanguage(declared=FrozenList((tests,))),
        ),
    })
    given = shell(
        tmp_path,
        known=known,
        environment=cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("run",)) == 0
    slow = capsys.readouterr().out.splitlines()[-4:]
    assert FrozenList(
        decode_json(line, schema=CheckLine).status for line in slow[::2]
    ) == ("passed", "skipped")
    assert FrozenList(
        decode_json(line, schema=RunResult).status for line in slow[1::2]
    ) == ("passed", "passed")


def run_in_temp(tmp_path: Path, *, check: Check) -> int:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": "".join(
                f'[[part]]\nlanguage = "python"\npath = "{name}"\n'
                for name in PARTS
            ),
            **{f"{name}/app.py": "VALUE = 1\n" for name in PARTS},
        }),
    )
    known = FrozenOrderedDict.of({
        "python": partial(
            loadable,
            FakeLanguage(declared=FrozenList((check,))),
        ),
    })
    (tmp_path / "temp").mkdir()
    temp = FrozenOrderedDict.of({"TMPDIR": str(tmp_path / "temp")})
    environment = cache_at(tmp_path / "cache") | temp
    given = shell(tmp_path, known=known, environment=environment)
    return commanded(given, given=("run",))


@defer
def passing(context: Context) -> Verdict:
    temp_text = context.environment.get("TMPDIR")
    temp = Path(temp_text) if temp_text is not None else context.logs
    for folder in (temp, context.logs):
        (folder / context.project.name).touch()
    return Verdict(status=Passed())


def part_of(logs: Path) -> str:
    part, _, _ = logs.name.partition(".")
    return part


def test_a_run_removes_its_temp_and_keeps_its_logs(tmp_path: Path) -> None:
    check = Check(name="test", run=Whole(run=passing), checkers=FrozenList())
    assert run_in_temp(tmp_path, check=check) == 0
    (root,) = (tmp_path / "temp").iterdir()
    logs = FrozenOrderedSet(part_of(found) for found in sorted(root.iterdir()))
    assert logs == FrozenOrderedSet(PARTS)


def test_run_and_verify_leave_mutation_out_of_the_gate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": (
                '[[part]]\nlanguage = "python"\npath = "."\n'
                'checks = ["test", "mutation"]\n'
            ),
            "app.py": "VALUE = 1\n",
        }),
    )
    origin = str(tmp_path / "origin.git")
    _ = git(GIT, "init", "-q", "--bare", origin, directory=str(tmp_path))
    _ = git(GIT, "remote", "add", "origin", origin, directory=str(project))
    tests = Check(name="test", run=Whole(run=passing), checkers=FrozenList())
    mutation = Check(
        name="mutation",
        run=Command(argv=FrozenList(("mutant",))),
        checkers=FrozenList(),
    )
    known = FrozenOrderedDict.of({
        "python": partial(
            loadable,
            FakeLanguage(declared=FrozenList((tests, mutation))),
        ),
    })
    given = shell(
        project, known=known, environment=GIT | cache_at(tmp_path / "cache")
    )
    assert commanded(given, given=("run",)) == 0
    assert '"check":"mutation"' not in capsys.readouterr().out
    assert commanded(given, given=("verify",)) == 0
    assert '"check":"mutation"' not in capsys.readouterr().out


def test_static_proves_only_the_fast_checks_and_a_full_run_reuses_them(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "."\n',
            "app.py": "VALUE = 1\n",
        }),
    )
    origin = str(tmp_path / "origin.git")
    _ = git(GIT, "init", "-q", "--bare", origin, directory=str(tmp_path))
    _ = git(GIT, "remote", "add", "origin", origin, directory=str(project))
    checks = FrozenList(
        Check(name=name, run=Whole(run=passing), checkers=FrozenList())
        for name in ("lint", "test", "mutation")
    )
    known = FrozenOrderedDict.of({
        "python": partial(loadable, FakeLanguage(declared=checks)),
    })
    given = shell(
        project, known=known, environment=GIT | cache_at(tmp_path / "cache")
    )
    assert commanded(given, given=("run", "--static", ".")) == 0
    lint, _ = capsys.readouterr().out.splitlines()
    first = decode_json(lint, schema=CheckLine)
    assert (first.check, first.status) == ("lint", "passed")
    assert commanded(given, given=("run",)) == 0
    reused, _, ran, _ = capsys.readouterr().out.splitlines()
    second = decode_json(reused, schema=CheckLine)
    assert (second.check, second.status, second.key) == (
        "lint",
        "recorded",
        first.key,
    )
    tests = decode_json(ran, schema=CheckLine)
    assert (tests.check, tests.status) == ("test", "passed")


def volume_tools(_standards: str, **_: Unpack[Project]) -> Ok[FrozenList[Tool]]:
    return Ok(FrozenList((SCC,)))


def without_scc(invocation: Invocation) -> Finished:
    program, *_ = invocation.argv
    if program == "scc":
        return Finished(status=127)
    return AT_PINS.run(invocation)


def test_mutate_runs_the_chosen_python_part_without_scc(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": "".join(
                f'[[part]]\nlanguage = "python"\npath = "{name}"\n'
                for name in PARTS
            ),
            **{f"{name}/app.py": "VALUE = 1\n" for name in PARTS},
        }),
    )
    mutation = Check(
        name="mutation",
        run=Whole(run=passing),
        checkers=FrozenList(),
    )
    fake = FakeLanguage(declared=FrozenList((FORMAT, mutation)))
    known = FrozenOrderedDict.of({
        "python": partial(Ok, replace(packaged(fake), tools=volume_tools)),
    })
    given = shell(
        tmp_path,
        tools=faked(without_scc, "scc"),
        known=known,
        environment=cache_at(tmp_path / "cache"),
    )
    assert commanded(given, given=("mutate", "b")) == 0
    check, result = capsys.readouterr().out.splitlines()
    measured = decode_json(check, schema=CheckLine)
    assert (measured.check, measured.status) == ("mutation", "passed")
    assert part_of(Path(decode_json(result, schema=RunResult).logs)) == "b"
