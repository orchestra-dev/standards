from os import getpid
from pathlib import Path
from typing import Final

import pytest
from standards_testkit.fakes import Spy
from std.collections import FrozenList

from checks.runtime.temp import kept_logs, owned, owner_of, swept

GONE: Final = 2**22 + 1


@pytest.mark.parametrize(
    ("name", "owner"),
    FrozenList((
        ("checks-run-123-abc", 123),
        ("checks-run-123-", None),
        ("checks-run-x-abc", None),
        ("tmpabc", None),
        ("other-run-123-abc", None),
    )),
)
def test_a_root_s_name_tells_its_owner(name: str, owner: int | None) -> None:
    assert owner_of(name) == owner


def test_a_sweep_removes_only_the_roots_of_gone_runs(tmp_path: Path) -> None:
    names = (f"checks-run-{GONE}-a", f"checks-run-{getpid()}-b", "tmpc")
    for name in names:
        (tmp_path / name / "logs").mkdir(parents=True)
    swept(tmp_path)
    remaining = sorted(found.name for found in tmp_path.iterdir())
    assert FrozenList(remaining) == names[1:]


def test_a_run_that_kept_no_logs_leaves_nothing(tmp_path: Path) -> None:
    told = Spy[str]()
    with owned(tmp_path, tell=told.record) as root:
        _ = (root.temp / "pytest-0").mkdir()
    assert not any(tmp_path.iterdir())
    assert not told.seen()


def test_a_run_keeps_the_failed_logs_and_says_where(tmp_path: Path) -> None:
    told = Spy[str]()
    with owned(tmp_path, tell=told.record) as root:
        _ = (root.temp / "pytest-0").mkdir()
        _ = (root.folder / "a.1").mkdir()
    (kept,) = tmp_path.iterdir()
    assert kept.name.startswith(f"checks-run-{getpid()}-")
    assert [found.name for found in kept.iterdir()] == ["a.1"]
    assert told.seen() == (kept_logs(kept),)


def interrupted(base: Path) -> None:
    with owned(base, tell=print) as root:
        _ = (root.temp / "pytest-0").mkdir()
        raise KeyboardInterrupt


def test_a_run_ended_by_an_error_still_removes_its_temp(tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt):
        interrupted(tmp_path)
    assert not any(tmp_path.iterdir())
