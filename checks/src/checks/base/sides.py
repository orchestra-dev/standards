from pathlib import PurePosixPath
from typing import Final, Literal, final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from std.collections import OrderedMapping

from checks.base.globs import declared_globs
from checks.base.values import any_match
lazy from checks.base.globs import Glob

type Side = Literal["sources", "tests"]
type Language = str

SIDES: Final[FrozenOrderedDict[str, Side]] = FrozenOrderedDict.of({
    "sources": "sources",
    "tests": "tests",
})
TEST_FOLDERS: Final = declared_globs((
    "**/test/**",
    "**/tests/**",
    "**/__tests__/**",
))
DATA_FOLDERS: Final = FrozenList(("**/tests/data/**",))


@final
@record
class Files:
    files: FrozenList[Glob]
    tests: FrozenList[Glob]

    def holds(self, path: str) -> bool:
        found = PurePosixPath(path)
        return any(glob.matches(found) for glob in self.files) and not is_data(
            path
        )

    def side(self, path: str) -> Side | None:
        if not self.holds(path):
            return None
        found = PurePosixPath(path)
        tests = TEST_FOLDERS + self.tests
        return (
            "tests" if any(glob.matches(found) for glob in tests) else "sources"
        )


type Languages = OrderedMapping[Language, Files]


def is_data(path: str) -> bool:
    return any_match(path, globs=DATA_FOLDERS)


def tests_of(files: Files) -> FrozenList[str]:
    return FrozenList(map(str, TEST_FOLDERS + files.tests))


def language_of(path: str, *, languages: Languages) -> Language | None:
    return next(
        (name for name, files in languages.items() if files.holds(path)),
        None,
    )
