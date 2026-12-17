from contextlib import suppress
from hashlib import sha256
from os import environ
from pathlib import Path
from typing import Protocol


class TestReport(Protocol):
    @property
    def failed(self) -> bool: ...

    @property
    def nodeid(self) -> str: ...


def killer_filename(key: str) -> str:
    return sha256(key.encode()).hexdigest()


def pytest_runtest_logreport(report: TestReport) -> None:
    key = environ.get("MUTANT_UNDER_TEST", "")
    folder = environ.get("CHECKS_MUTMUT_KILLERS")
    if not report.failed or "__mutmut_" not in key or folder is None:
        return
    path = Path(folder) / killer_filename(key)
    with suppress(FileExistsError), path.open("x", encoding="utf-8") as handle:
        _ = handle.write(report.nodeid)
