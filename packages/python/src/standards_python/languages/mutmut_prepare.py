from json import dumps
from pathlib import Path
from sys import argv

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
from mutmut_runner import install


def prepare(*, jobs: int, excluded: list[str], sources: list[str]) -> None:
    config().do_not_mutate.extend(excluded)
    install()
    set_mutant_under_test("mutant_generation")
    Path("mutants").mkdir(exist_ok=True)
    copy_src_dir()
    copy_also_copy_files()
    setup_source_paths()
    store_lines_covered_by_tests()
    create_mutants(jobs)
    for name in sources:
        source = Path(name)
        data = SourceFileMutationData(path=source)
        data.load()
        if data.exit_code_by_key:
            _ = Path(f"mutants/{source}.diffs").write_text(
                dumps({
                    key: get_diff_for_mutant(key, path=source)
                    for key in data.exit_code_by_key
                }),
                encoding="utf-8",
            )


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
