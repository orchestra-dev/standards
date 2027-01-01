from functools import partial
from math import ceil, isfinite
from pathlib import PurePath, PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.mutation import Fate, Tally, fate_tally
from checks.base.values import Finding, normalized
from librarian.core.verification import ScopeName
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.consumers import grouped
from std.record import field, record
from std.schema import camel, keyed

UNSCORED: Final = FrozenOrderedDict.of({
    "Survived": "survived",
    "NoCoverage": "ran under no test",
})
STRYKER_FATES: Final[FrozenOrderedDict[str, Fate]] = FrozenOrderedDict.of({
    "Killed": "killed",
    "Survived": "survived",
    "NoCoverage": "uncovered",
})

STRYKER_FINISHED: Final = FrozenOrderedSet((
    *STRYKER_FATES,
    "Ignored",
    "CompileError",
))


def stryker_tally(statuses: Iterable[str]) -> Tally:
    return fate_tally(
        FrozenList(
            fate for status in statuses if (fate := STRYKER_FATES.get(status))
        ),
    )


@final
@record(unknown="ignore")
class Line:
    line: int


@final
@keyed(camel)
@record(unknown="ignore")
class VitestCase:
    full_name: str
    status: str
    failure_messages: FrozenList[str] = field(default_factory=FrozenList[str])
    location: Line | None = None


@final
@keyed(camel)
@record(unknown="ignore")
class VitestFile:
    name: PurePosixPath
    status: str
    assertion_results: FrozenList[VitestCase]
    message: str = ""
    start_time: float | None = None
    end_time: float | None = None


@final
@record(unknown="ignore")
class StrykerLocation:
    start: Line


@final
@keyed(camel)
@record(unknown="ignore")
class StrykerMutant:
    mutator_name: str
    status: str
    location: StrykerLocation
    replacement: str = ""


@final
@record(unknown="ignore")
class StrykerFile:
    mutants: FrozenList[StrykerMutant]


def first_line(text: str) -> str:
    first, *_ = (*text.strip().splitlines(), "")
    return first


def relative(root: PurePath, *, name: PurePosixPath) -> PurePosixPath:
    directory = normalized(root.as_posix())
    folder = PurePosixPath(directory)
    reported = normalized(name.as_posix())
    path = PurePosixPath(reported)
    if path != folder and path.is_relative_to(folder):
        return path.relative_to(folder)
    return path


def failed_test(path: PurePosixPath, *, case: VitestCase) -> Finding:
    message = next(iter(case.failure_messages), "")
    failure = first_line(message)
    return Finding(
        rule="vitest",
        message=f"{case.full_name}: {failure}" if failure else case.full_name,
        path=path,
        line=case.location.line if case.location else None,
    )


def test_file(root: PurePath, *, file: VitestFile) -> FrozenList[Finding]:
    path = relative(root, name=file.name)
    cases = FrozenList(
        failed_test(path, case=case)
        for case in file.assertion_results
        if case.status == "failed"
    )
    if cases or file.status != "failed":
        return cases
    message = first_line(file.message) or "the test file failed"
    return FrozenList((Finding(rule="vitest", message=message, path=path),))


def vitest(files: Iterable[VitestFile], *, root: PurePath) -> Iterator[Finding]:
    return (finding for file in files for finding in test_file(root, file=file))


MILLISECONDS: Final = 1000


def file_seconds(start_ms: float | None, *, end_ms: float | None) -> int | None:
    match start_ms, end_ms:
        case (None, _) | (_, None):
            return None
        case _:
            elapsed = end_ms - start_ms
    if not isfinite(elapsed) or elapsed < 0:
        return None
    return ceil(elapsed / MILLISECONDS)


def test_scope(file: VitestFile, *, root: PurePath) -> ScopeName:
    path = relative(root, name=file.name)
    return ScopeName(path.as_posix())


def vitest_times(
    files: Iterable[VitestFile],
    *,
    root: PurePath,
) -> Iterator[tuple[ScopeName, int]]:
    by_file = files ^ grouped(by=partial(test_scope, root=root))
    for scope, runs in by_file.items():
        measured = (
            elapsed
            for run in runs
            if (elapsed := file_seconds(run.start_time, end_ms=run.end_time))
            is not None
        )
        if (longest := max(measured, default=None)) is not None:
            yield scope, longest


def survivor(
    path: PurePosixPath,
    *,
    mutant: StrykerMutant,
    fate: str,
) -> Finding:
    replacement = first_line(mutant.replacement)
    return Finding(
        rule=f"stryker/{mutant.status}",
        message=f"{mutant.mutator_name} mutant {fate}"
        + (f": {replacement}" if replacement else ""),
        path=path,
        line=mutant.location.start.line,
    )
