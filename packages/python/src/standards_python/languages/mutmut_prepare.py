from importlib import import_module
from importlib.metadata import version
from json import dumps
from pathlib import Path
from sys import argv
from typing import Protocol, cast

from mutmut.__main__ import create_mutants, store_lines_covered_by_tests
from mutmut.configuration import config
from mutmut.mutation.data import SourceFileMutationData
from mutmut.mutation.diff_apply import get_diff_for_mutant
from mutmut.mutation.trampoline import set_mutant_under_test
from mutmut.utils.file_utils import (
    copy_also_copy_files,
    copy_src_dir,
    setup_source_paths,
)


class MutationGenerator(Protocol):
    @staticmethod
    def install() -> None: ...


def generated(*, jobs: int, excluded: list[str], marker: Path) -> None:
    if marker.is_file():
        return
    config().do_not_mutate.extend(excluded)
    generator = cast("MutationGenerator", import_module("mutmut_runner"))
    generator.install()
    set_mutant_under_test("mutant_generation")
    Path("mutants").mkdir(exist_ok=True)
    copy_src_dir()
    copy_also_copy_files()
    setup_source_paths()
    store_lines_covered_by_tests()
    _ = create_mutants(jobs)
    _ = marker.write_text(version("mutmut"), encoding="utf-8")


def prepared_diffs(source: Path) -> None:
    report = Path(f"mutants/{source}.diffs")
    generated_source = Path("mutants", source)
    if not generated_source.is_file() or (
        report.is_file()
        and report.stat().st_mtime_ns >= generated_source.stat().st_mtime_ns
    ):
        return
    data = SourceFileMutationData(path=source)
    data.load()
    _ = report.write_text(
        dumps({
            key: get_diff_for_mutant(key, path=source)
            for key in data.exit_code_by_key
        }),
        encoding="utf-8",
    )


def prepare(*, jobs: int, excluded: list[str], sources: list[str]) -> None:
    generated(
        jobs=jobs,
        excluded=excluded,
        marker=Path("mutants/checks-mutmut-version"),
    )
    for name in sources:
        prepared_diffs(Path(name))


def main() -> None:
    _, jobs, *paths = argv
    separator = paths.index("--")
    prepare(
        jobs=int(jobs),
        excluded=paths[:separator],
        sources=paths[separator + 1 :],
    )


if __name__ == "__main__":
    main()
