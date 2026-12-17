from contextlib import contextmanager, suppress
from os import getpid, kill
from pathlib import Path
from tempfile import gettempdir, mkdtemp
from time import time
from typing import Final, final
lazy from collections.abc import Generator

from std.record import record
from std.result import Err, catching
lazy from std.collections import OrderedMapping

from checks.runtime.process import removed

PREFIX: Final = "checks-run-"
TMPDIR: Final = "TMPDIR"
TEMP: Final = "temp"
DAY: Final = 24 * 60 * 60


@final
@record
class RunRoot:
    folder: Path
    temp: Path


def owner_of(name: str) -> int | None:
    pid, _, rest = name.removeprefix(PREFIX).partition("-")
    owned = name.startswith(PREFIX) and pid.isdecimal() and rest
    return int(pid) if owned else None


@catching(ProcessLookupError)
def signal_process(pid: int) -> None:
    with suppress(PermissionError):
        kill(pid, 0)


def alive(pid: int) -> bool:
    result = signal_process(pid)
    return not isinstance(result, Err)


def stale(found: Path, *, before: float) -> bool:
    owner = owner_of(found.name)
    return (
        owner is not None
        and found.is_dir()
        and not alive(owner)
        and found.stat().st_mtime < before
    )


def swept(base: Path) -> None:
    before = time() - DAY
    for found in base.iterdir():
        if stale(found, before=before):
            removed(found)


def base_of(environment: OrderedMapping[str, str]) -> Path:
    return Path(environment.get(TMPDIR) or gettempdir())


def made(base: Path) -> RunRoot:
    folder = Path(mkdtemp(prefix=f"{PREFIX}{getpid()}-", dir=base))
    root = RunRoot(folder=folder, temp=folder / TEMP)
    root.temp.mkdir()
    return root


def ended(root: RunRoot) -> None:
    removed(root.temp)
    if not any(root.folder.iterdir()):
        root.folder.rmdir()


@contextmanager
def owned(base: Path) -> Generator[RunRoot]:
    swept(base)
    root = made(base)
    try:
        yield root
    finally:
        ended(root)


def logs_in(root: RunRoot | None, *, name: str) -> Path:
    if root is None:
        return Path(mkdtemp())
    return Path(mkdtemp(prefix=f"{name}.", dir=root.folder))
