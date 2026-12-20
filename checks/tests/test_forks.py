from dataclasses import replace
from functools import partial
from os import getpid, process_cpu_count
from time import monotonic, sleep
from typing import Final
lazy from pathlib import Path

from standards_testkit.fakes import Spy
from standards_testkit.shells import cache_at, shell
from std.collections import FrozenList, FrozenOrderedDict

from checks.runtime.forks import UNFINISHED, concurrently
lazy from checks.plan.host import Shell

AVAILABLE: Final = process_cpu_count() or 1
WORK_SECONDS: Final = 0.1


def telling(name: str, status: int, given: Shell) -> int:
    _ = given.write(f"{name} {getpid()}\n")
    _ = given.tell(f"{name} told\n")
    _ = given.write(f"{name} done\n")
    return status


def broken(given: Shell) -> int:
    message = f"{given.folder} broke"
    raise ValueError(message)


def pooled(folder: Path) -> Shell:
    return shell(folder, environment=cache_at(folder))


def collected(tmp_path: Path) -> tuple[Shell, Spy[str]]:
    seen = Spy[str]()
    return replace(pooled(tmp_path), write=seen.record, tell=seen.record), seen


def test_tasks_run_in_their_own_processes_keeping_their_lines_together(
    tmp_path: Path,
) -> None:
    given, seen = collected(tmp_path)
    tasks = (
        ("a", partial(telling, "a", 0)),
        ("b", partial(telling, "b", 3)),
        ("c", broken),
    )
    assert concurrently(tasks, shell=given) == FrozenOrderedDict.of({
        "a": 0,
        "b": 3,
        "c": UNFINISHED,
    })
    *lines, crash = seen.seen()
    first, told, second, other = lines
    assert told == "a told\n"
    assert other == "b told\n"
    assert first.startswith("a ")
    assert first.endswith("\na done\n")
    assert second.startswith("b ")
    assert f" {getpid()}\n" not in first + second
    assert crash.startswith("Traceback")
    assert crash.endswith(f"ValueError: {tmp_path} broke\n")


def test_one_task_runs_in_this_process(tmp_path: Path) -> None:
    given, seen = collected(tmp_path)
    assert concurrently(
        (("a", partial(telling, "a", 1)),),
        shell=given,
    ) == FrozenOrderedDict.of({"a": 1})
    assert seen.seen() == (f"a {getpid()}\n", "a told\n", "a done\n")


def spanned(path: Path, given: Shell) -> int:
    start = monotonic()
    sleep(WORK_SECONDS)
    _ = given.write(f"{path.name} ran\n")
    _ = path.write_text(f"{start} {monotonic()}", encoding="utf-8")
    return 0


def parts_run(pool: Path, given: Shell, *, run: str, spans: Path) -> int:
    tasks = FrozenList(
        (str(index), partial(spanned, spans / f"{run}{index}"))
        for index in range(AVAILABLE)
    )
    placed = replace(given, environment=cache_at(pool))
    return max(concurrently(tasks, shell=placed).values())


def test_two_runs_of_a_part_per_slot_run_no_more_parts_than_slots(
    tmp_path: Path,
) -> None:
    spans = tmp_path / "spans"
    spans.mkdir()
    runs = FrozenList(
        (run, partial(parts_run, tmp_path / "pool", run=run, spans=spans))
        for run in ("a", "b")
    )
    statuses = concurrently(runs, shell=pooled(tmp_path / "runs"))
    assert statuses == FrozenOrderedDict.of({"a": 0, "b": 0})
    found = FrozenList(
        FrozenList(float(time) for time in path.read_text().split())
        for path in spans.iterdir()
    )
    assert len(found) == 2 * AVAILABLE
    running = (
        sum(start <= moment < end for start, end in found)
        for moment, _ in found
    )
    assert max(running) <= AVAILABLE
