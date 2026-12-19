from pathlib import PurePosixPath
from typing import Final

from std.collections import FrozenOrderedDict
lazy from std.collections import OrderedMapping

from checks.base.globs import declared_globs
from checks.base.sides import Files, Side, language_of

LANGUAGES: Final = FrozenOrderedDict.of({
    "script": Files(
        files=declared_globs(("**/*.py",)),
        tests=declared_globs(("**/test_*.py",)),
    ),
    "markup": Files(
        files=declared_globs(("**/*.ts",)),
        tests=declared_globs(("**/*.spec.*",)),
    ),
})


def side_of(
    path: PurePosixPath,
    *,
    languages: OrderedMapping[str, Files],
) -> Side | None:
    return next(
        (side for files in languages.values() if (side := files.side(path))),
        None,
    )


def test_a_file_in_a_test_folder_or_named_a_test_is_a_test() -> None:
    for path in (
        "tests/helpers.py",
        "pkg/test/x.py",
        "src/__tests__/a.ts",
        "pkg/test_core.py",
        "src/a.spec.ts",
    ):
        assert side_of(PurePosixPath(path), languages=LANGUAGES) == "tests", (
            path
        )


def test_every_other_file_of_a_language_is_a_source() -> None:
    for path in ("pkg/core.py", "pkg/testing.py", "src/contest.ts"):
        assert side_of(PurePosixPath(path), languages=LANGUAGES) == "sources", (
            path
        )


def test_a_file_of_no_language_has_neither_language_nor_side() -> None:
    for path in ("tests/data.json", "pyproject.toml", "src/a.spec.css"):
        assert language_of(PurePosixPath(path), languages=LANGUAGES) is None, (
            path
        )
        assert side_of(PurePosixPath(path), languages=LANGUAGES) is None, path


def test_a_file_belongs_to_the_language_whose_globs_hold_it() -> None:
    assert (
        language_of(PurePosixPath("src/a.ts"), languages=LANGUAGES) == "markup"
    )
    assert (
        language_of(PurePosixPath("pkg/a.py"), languages=LANGUAGES) == "script"
    )


def test_a_file_under_tests_data_is_data_of_no_language_or_side() -> None:
    for path in ("tests/data/repos/pkg/mod.py", "pkg/tests/data/a.ts"):
        assert language_of(PurePosixPath(path), languages=LANGUAGES) is None, (
            path
        )
        assert side_of(PurePosixPath(path), languages=LANGUAGES) is None, path
