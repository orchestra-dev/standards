from os import getpid, utime
from pathlib import Path
from typing import Final

import pytest
from std.collections import FrozenList
from std.result import raised
from std.runtime import run

from checks.runtime.temp import DAY, logs_in, owned, owner_of, swept

GONE: Final = 2**22 + 1


@pytest.mark.parametrize(
    ("name", "owner"),
    FrozenList(
        ("checks-run-123-abc", 123),
        ("checks-run-123-", None),
        ("checks-run-x-abc", None),
        ("tmpabc", None),
        ("other-run-123-abc", None),
    ),
)
def test_a_root_s_name_tells_its_owner(name: str, owner: int | None) -> None:
    assert owner_of(name) == owner


def test_a_sweep_removes_only_the_day_old_roots_of_gone_runs(
    tmp_path: Path,
) -> None:
    stale = f"checks-run-{GONE}-old"
    kept = (f"checks-run-{GONE}-new", f"checks-run-{getpid()}-mine", "tmpc")
    for name in (stale, *kept):
        (tmp_path / name / "logs").mkdir(parents=True)
    old = (tmp_path / stale).stat().st_mtime - DAY - 1
    utime(tmp_path / stale, (old, old))
    swept(tmp_path)
    remaining = sorted(found.name for found in tmp_path.iterdir())
    assert FrozenList.of(remaining) == FrozenList.of(sorted(kept))


def test_a_run_with_no_logs_leaves_nothing(tmp_path: Path) -> None:
    with owned(tmp_path) as root:
        _ = (root.temp / "pytest-0").mkdir()
    assert not any(tmp_path.iterdir())


def test_a_run_keeps_its_logs_and_removes_its_temp(tmp_path: Path) -> None:
    with owned(tmp_path) as root:
        _ = (root.temp / "pytest-0").mkdir()
        folder = raised(logs_in(root, name="a") > run(core_limit=1))
    [kept] = tmp_path.iterdir()
    assert kept.name.startswith(f"checks-run-{getpid()}-")
    assert folder.name.startswith("a.")
    assert FrozenList.of(kept.iterdir()) == (folder,)


def interrupted(base: Path) -> None:
    with owned(base) as root:
        _ = (root.temp / "pytest-0").mkdir()
        raise KeyboardInterrupt


def test_a_run_ended_by_an_error_still_removes_its_temp(tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt):
        interrupted(tmp_path)
    assert not any(tmp_path.iterdir())
