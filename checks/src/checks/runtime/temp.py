from contextlib import contextmanager, suppress
from os import getpid, kill
from pathlib import Path
from tempfile import gettempdir, mkdtemp
from typing import Final, final
lazy from collections.abc import Callable, Generator, Mapping

from std.record import record

from checks.runtime.process import removed

PREFIX: Final = "checks-run-"
TMPDIR: Final = "TMPDIR"
TEMP: Final = "temp"


@final
@record
class RunRoot:
    folder: Path
    temp: Path


def owner_of(name: str) -> int | None:
    pid, _, rest = name.removeprefix(PREFIX).partition("-")
    owned = name.startswith(PREFIX) and pid.isdecimal() and rest
    return int(pid) if owned else None


def alive(pid: int) -> bool:
    try:
        with suppress(PermissionError):
            kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def swept(base: Path) -> None:
    for found in base.iterdir():
        owner = owner_of(found.name)
        if owner is not None and found.is_dir() and not alive(owner):
            removed(str(found))


def base_of(environment: Mapping[str, str]) -> Path:
    return Path(environment.get(TMPDIR) or gettempdir())


def made(base: Path) -> RunRoot:
    folder = Path(mkdtemp(prefix=f"{PREFIX}{getpid()}-", dir=base))
    root = RunRoot(folder=folder, temp=folder / TEMP)
    root.temp.mkdir()
    return root


def kept_logs(folder: Path) -> str:
    return f"checks: kept the logs of the failed parts in {folder}\n"


def ended(root: RunRoot, *, tell: Callable[[str], object]) -> None:
    removed(str(root.temp))
    if any(root.folder.iterdir()):
        _ = tell(kept_logs(root.folder))
        return
    root.folder.rmdir()


@contextmanager
def owned(base: Path, *, tell: Callable[[str], object]) -> Generator[RunRoot]:
    swept(base)
    root = made(base)
    try:
        yield root
    finally:
        ended(root, tell=tell)


def logs_in(root: RunRoot | None, *, name: str) -> str:
    if root is None:
        return mkdtemp()
    return mkdtemp(prefix=f"{name}.", dir=root.folder)


def tidied(status: int, *, root: RunRoot | None, logs: str) -> int:
    if root is not None and not status:
        removed(logs)
    return status
