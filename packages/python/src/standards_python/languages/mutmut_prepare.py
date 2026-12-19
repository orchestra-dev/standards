from os import environ
from pathlib import Path
from sys import argv
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from standards_python.languages import mutmut_runner
else:
    lazy import mutmut_runner


if __name__ == "__main__":
    _, jobs, *excluded = argv
    mutmut_runner.generated(
        jobs=int(jobs),
        excluded=excluded,
        marker=Path(environ.get("CHECKS_MUTMUT_WORKSPACE", "mutants"))
        / "checks-mutmut-version",
    )
