from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from sys import argv
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from mutmut.__main__ import create_mutants, store_lines_covered_by_tests
from mutmut.configuration import config
from mutmut.mutation.trampoline import set_mutant_under_test
from mutmut.utils.file_utils import (
    copy_also_copy_files,
    copy_src_dir,
    setup_source_paths,
)

if TYPE_CHECKING:
    from standards_python.languages import mutmut_runner
else:
    lazy import mutmut_runner


def generated(*, jobs: int, excluded: Sequence[str], marker: Path) -> None:
    if marker.is_file():
        return
    try:
        config().do_not_mutate.extend(excluded)
        mutmut_runner.install()
        set_mutant_under_test("mutant_generation")
    except Exception as error:
        message = "mutmut failed to configure mutation preparation"
        raise RuntimeError(message) from error
    Path("mutants").mkdir(exist_ok=True)
    try:
        copy_src_dir()
        copy_also_copy_files()
        setup_source_paths()
        store_lines_covered_by_tests()
        _ = create_mutants(jobs)
    except Exception as error:
        message = "mutmut failed to prepare mutations"
        raise RuntimeError(message) from error
    saved(marker, contents=version("mutmut"))


def saved(path: Path, *, contents: str) -> None:
    with NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        encoding="utf-8",
        delete=False,
    ) as temporary:
        _ = temporary.write(contents)
    _ = Path(temporary.name).replace(path)


def main() -> None:
    _, jobs, *excluded = argv
    generated(
        jobs=int(jobs),
        excluded=excluded,
        marker=Path("mutants/checks-mutmut-version"),
    )


if __name__ == "__main__":
    main()
