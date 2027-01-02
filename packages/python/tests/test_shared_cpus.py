from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available, project_index
from standards_python.rules import std_api, symbol_rules

FILE: Final = PurePosixPath("src/check.py")
RUNTIME: Final = """\
from std._cores import held_slots
def reserved_cores(*, at_most=None, wait=False):
    return held_slots(at_most=at_most, wait=wait)
"""
SHARED: Final = """\
from os import environ
from pathlib import Path
def _slot_folder():
    cache = environ.get("XDG_CACHE_HOME")
    root = Path(cache) if cache else Path.home() / ".cache"
    slots = root / "standards" / "slots"
    return slots
def held_slots(*, at_most, wait):
    return lock(_slot_folder())
"""
PREAMBLE: Final = """\
from std.command import Argv as Words, executed as launch, executed, ToFile, MERGED, checked
from std.files import exclusive, waiting
from os import process_cpu_count as capacity
import multiprocessing as mp
import fcntl
import os
"""
MUTANTS: Final = """\
def check(log):
    count = os.process_cpu_count() or 1
    return Words("cargo", "mutants", "--jobs", str(count)) >> launch(stdout=ToFile(path=log, mode="append"), stderr=MERGED) >> checked
"""
SLOTS: Final = """\
def hold(parent):
    size = capacity() or 1
    for number in range(size):
        path = parent / str(number)
        handle = os.open(path, os.O_CREAT | os.O_RDWR)
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield handle
"""


def diagnostics(
    root: Path,
    code: str,
    *,
    api: tuple[str, str] = (RUNTIME, SHARED),
    path: PurePosixPath = FILE,
    exceptions: str = "",
) -> Iterator[int]:
    runtime, cores = api
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/runtime.py": runtime,
            "std/_cores.py": cores,
            "std/command.py": "class Argv:\n    def __init__(self, *words): ...\ndef executed(argv, **options): ...\nclass ToFile: ...\nMERGED = sentinel()\nchecked = step(check)\n",
            "std/files.py": "def exclusive(): ...\ndef waiting(attempt): ...\n",
        }),
    )
    provided = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({path: PREAMBLE + code}),
        exceptions=load(exceptions),
        index=project_index(root),
        policy=symbol_rules.Policy(provided=provided),
    )
    return (
        f.line or 0
        for f in outcome.findings
        if f.rule == "shared-cpu-reservation"
    )


@pytest.mark.parametrize(
    "source",
    FrozenList(
        MUTANTS,
        "size = mp.cpu_count()\nargs = ('uv', 'run', 'mutmut', 'run', '--max-children', str(size))\nWords(*args) >> executed",
        "Words('cargo-mutants', '--jobs', str(capacity() or 1)) >> launch(stdout=ToFile(path=log), stderr=MERGED) >> checked",
        "Words('cargo', 'build', '-j', str(os.cpu_count())) >> launch",
        "Words('pytest', '-n', str(capacity())) >> launch",
        """Words("cargo", "mutants", f"--jobs={capacity()}") >> launch""",
        SLOTS,
        SLOTS.replace("str(number)", "f'slot-{number}.lock'"),
        "for cpu in range(capacity() or 1):\n    yield from parent / str(cpu) >> exclusive()",
        "for cpu in range(capacity() or 1):\n    yield from parent / str(cpu) >> waiting(exclusive())",
        "for idx in range(mp.cpu_count()):\n    with open(parent / f'{idx}.lock', 'w') as fh:\n        fcntl.flock(fh, fcntl.LOCK_EX)",
    ),
)
def test_tool_or_lock_consumes_the_machine_count(
    tmp_path: Path,
    source: str,
) -> None:
    [line] = diagnostics(tmp_path, source)
    assert line > len(PREAMBLE.splitlines())


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "count = os.cpu_count()\nreport(count)",
        MUTANTS.replace("os.process_cpu_count() or 1", "granted"),
        MUTANTS.replace("os.process_cpu_count() or 1", "1"),
        MUTANTS.replace("log):", "log, os):"),
        MUTANTS.replace("log):", "log, Words):"),
        MUTANTS.replace('"--jobs"', '"--timeout"'),
        MUTANTS.replace('"cargo"', '"echo"'),
        MUTANTS.replace('"mutants"', '"custom"'),
        MUTANTS.replace('"--jobs"', '"--", "--jobs"'),
        MUTANTS.replace("str(count)", "str(min(owned, count))"),
        "Words('echo', 'mutmut', 'run', '--max-children', str(capacity())) >> launch",
        "Words('cargo', 'test', '--jobs', '1', '--', str(capacity())) >> launch",
        "for idx in range(capacity()):\n    touch(folder / str(idx))",
        SLOTS.replace("capacity() or 1", "file_count"),
        SLOTS.replace("str(number)", "'index'"),
        SLOTS.replace("flock(handle", "flock(index"),
        SLOTS.replace("LOCK_EX", "LOCK_SH"),
        SLOTS.replace("yield handle", "queue(handle)\n    os.fork()"),
        SLOTS.replace("yield handle", "os.fork()\n        yield handle"),
        "with open(lockpath, 'a') as fp:\n    fcntl.flock(fp, fcntl.LOCK_EX)",
    ),
)
def test_ownership_or_an_unrelated_count_stays_with_the_caller(
    tmp_path: Path,
    source: str,
) -> None:
    assert not FrozenList.of(diagnostics(tmp_path, source))


def test_shared_slots_require_the_project_implementation(
    tmp_path: Path,
) -> None:
    private = "def _slot_folder(): return Path(gettempdir()) / 'slots'\ndef held_slots(**options): ...\n"
    assert not FrozenList.of(
        diagnostics(tmp_path, MUTANTS, api=(RUNTIME, private))
    )
    unrelated = diagnostics(
        tmp_path,
        MUTANTS,
        api=(RUNTIME, SHARED.replace('"standards"', '"other"')),
    )
    assert not FrozenList.of(unrelated)
    temporary = diagnostics(
        tmp_path,
        MUTANTS,
        api=(RUNTIME, SHARED.replace("XDG_CACHE_HOME", "TMPDIR")),
    )
    assert not FrozenList.of(temporary)
    incompatible = diagnostics(
        tmp_path,
        MUTANTS,
        api=(RUNTIME.replace("wait=False", "forever=False"), SHARED),
    )
    assert not FrozenList.of(incompatible)
    assert not FrozenList.of(
        diagnostics(
            tmp_path,
            MUTANTS,
            api=(
                "def reserved_cores(*, at_most=None, wait=False): ...\n",
                SHARED,
            ),
        )
    )
    fixture = diagnostics(
        tmp_path, MUTANTS, path=PurePosixPath("tests/test_tools.py")
    )
    assert not FrozenList.of(fixture)
    assert not available(
        context(tmp_path), role="runtime", requested=std_api.SYMBOL_APIS
    )


def test_reservation_exception_stays_inside_one_check(tmp_path: Path) -> None:
    note = entry(str(FILE), rule="shared-cpu-reservation")
    [line] = diagnostics(
        tmp_path,
        MUTANTS + MUTANTS.replace("check(", "second("),
        exceptions=note + 'names = ["check"]\n',
    )
    assert line == 12
