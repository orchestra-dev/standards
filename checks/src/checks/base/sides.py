from typing import Final, Literal, final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from std.collections import OrderedMapping

from checks.base.values import any_match

type Side = Literal["sources", "tests"]
type Language = str

SIDES: Final[FrozenOrderedDict[str, Side]] = FrozenOrderedDict.of({
    "sources": "sources",
    "tests": "tests",
})
TEST_FOLDERS: Final = FrozenList((
    "**/test/**",
    "**/tests/**",
    "**/__tests__/**",
))
DATA_FOLDERS: Final = FrozenList(("**/tests/data/**",))


@final
@record
class Files:
    files: FrozenList[str]
    tests: FrozenList[str]

    def holds(self, path: str) -> bool:
        return any_match(path, globs=self.files) and not is_data(path)

    def side(self, path: str) -> Side | None:
        if not self.holds(path):
            return None
        return "tests" if any_match(path, globs=tests_of(self)) else "sources"


type Languages = OrderedMapping[Language, Files]


def is_data(path: str) -> bool:
    return any_match(path, globs=DATA_FOLDERS)


def tests_of(files: Files) -> FrozenList[str]:
    return TEST_FOLDERS + files.tests


def language_of(path: str, *, languages: Languages) -> Language | None:
    return next(
        (name for name, files in languages.items() if files.holds(path)),
        None,
    )
