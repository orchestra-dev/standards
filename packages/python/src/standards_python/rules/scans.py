from pathlib import PurePosixPath
from typing import Final, Protocol, final

from checks.base.exceptions import RULES
from checks.base.values import summarized
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record, stateful
lazy from checks.base.comments import ParseStatus
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome
lazy from librarian.core.verification import LocalBinding
lazy from std.collections import OrderedCollection

from standards_python.rules.source import completed
lazy from standards_python.rules.source import Finding
lazy from standards_python.rules.type_applications import IndexSymbols

NO_PATHS: Final = FrozenOrderedSet[PurePosixPath]()


@final
@record
class FileScan:
    parse_status: ParseStatus
    findings: FrozenList[Finding]


@final
@record
class Reused:
    @property
    def findings(self) -> FrozenList[Finding]:
        return FrozenList()


@final
@record
class Scan:
    files: FrozenOrderedDict[PurePosixPath, FileScan | Reused]
    reasons: FrozenOrderedDict[PurePosixPath, str]
    exceptions: Exceptions
    problems: FrozenList[str] = FrozenList()
    local: LocalBinding | None = None

    def outcome(self) -> Outcome:
        if self.problems:
            return summarized(self.problems)
        return completed(
            RULES,
            found=FrozenOrderedDict(
                (path, scan.findings) for path, scan in self.files.items()
            ),
            exceptions=self.exceptions,
        )


class Inspect(Protocol):
    @staticmethod
    def __call__(
        path: PurePosixPath,
        /,
        *,
        index: IndexSymbols,
    ) -> FileScan: ...


class IndexForFile(Protocol):
    @staticmethod
    def __call__(path: PurePosixPath, /) -> IndexSymbols: ...


class RequireSource(Protocol):
    @staticmethod
    def __call__(path: PurePosixPath, /, *, source: PurePosixPath) -> None: ...


@final
@stateful
class Selection:
    index: IndexForFile
    require_source: RequireSource | None = None
    reasons: FrozenOrderedDict[PurePosixPath, str] = FrozenOrderedDict()
    reusable: FrozenOrderedSet[PurePosixPath] = FrozenOrderedSet()

    def scan(
        self,
        paths: OrderedCollection[PurePosixPath],
        *,
        inspect: Inspect,
        exceptions: Exceptions,
        required: OrderedCollection[PurePosixPath] = NO_PATHS,
    ) -> Scan:
        return Scan(
            files=FrozenOrderedDict(
                (
                    path,
                    Reused()
                    if path in self.reusable and path not in required
                    else inspect(path, index=self.index(path)),
                )
                for path in paths
            ),
            reasons=self.reasons,
            exceptions=exceptions,
        )
