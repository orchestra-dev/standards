from collections.abc import Sequence
from importlib import import_module
from importlib.metadata import version
from json import dumps
from pathlib import Path
from sys import argv
from tempfile import NamedTemporaryFile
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


def generated(*, jobs: int, excluded: Sequence[str], marker: Path) -> None:
    if marker.is_file():
        return
    config().do_not_mutate.extend(excluded)
    generator = cast(
        "MutationGenerator", cast("object", import_module("mutmut_runner"))
    )
    generator.install()
    set_mutant_under_test("mutant_generation")
    Path("mutants").mkdir(exist_ok=True)
    copy_src_dir()
    copy_also_copy_files()
    setup_source_paths()
    store_lines_covered_by_tests()
    _ = create_mutants(jobs)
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


def prepared_diffs(source: Path) -> None:
    report = Path(f"mutants/{source}.diffs")
    generated_source = Path("mutants", source)
    if not generated_source.is_file():
        report.parent.mkdir(parents=True, exist_ok=True)
        saved(report, contents="{}")
        return
    if (
        report.is_file()
        and report.stat().st_mtime_ns >= generated_source.stat().st_mtime_ns
    ):
        return
    data = SourceFileMutationData(path=source)
    data.load()
    entries = ",".join(
        f"{dumps(key)}:{dumps(get_diff_for_mutant(key, path=source))}"
        for key in data.exit_code_by_key
    )
    saved(report, contents="{" + entries + "}")


def prepare(
    *, jobs: int, excluded: Sequence[str], sources: Sequence[str]
) -> None:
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
