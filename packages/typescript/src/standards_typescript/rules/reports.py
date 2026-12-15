from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable

from checks.base.mutation import Fate, Tally, tallied
from checks.base.values import Finding, normalized
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from checks.base.collections import ReadableSequence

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
    return tallied(
        FrozenList(
            fate for status in statuses if (fate := STRYKER_FATES.get(status))
        ),
    )


@final
@record
class Line:
    line: int


@final
@record
class VitestCase:
    full_name: str
    status: str
    failure_messages: ReadableSequence[str] = ()
    location: Line | None = None


@final
@record
class VitestFile:
    name: str
    status: str
    assertion_results: ReadableSequence[VitestCase]
    message: str = ""


@final
@record
class StrykerLocation:
    start: Line


@final
@record
class StrykerMutant:
    mutator_name: str
    status: str
    location: StrykerLocation
    replacement: str = ""


@final
@record
class StrykerFile:
    mutants: ReadableSequence[StrykerMutant]


def first_line(text: str) -> str:
    first, *_ = (*text.strip().splitlines(), "")
    return first


def relative(root: str, *, path: str) -> str:
    return normalized(path).removeprefix(f"{normalized(root)}/")


def failed_test(path: str, *, case: VitestCase) -> Finding:
    failure = first_line(next(iter(case.failure_messages), ""))
    return Finding(
        rule="vitest",
        message=f"{case.full_name}: {failure}" if failure else case.full_name,
        path=PurePosixPath(path),
        line=case.location.line if case.location else None,
    )


def test_file(root: str, *, file: VitestFile) -> FrozenList[Finding]:
    path = relative(root, path=file.name)
    cases = FrozenList(
        failed_test(path, case=case)
        for case in file.assertion_results
        if case.status == "failed"
    )
    if cases or file.status != "failed":
        return cases
    message = first_line(file.message) or "the test file failed"
    return FrozenList((
        Finding(rule="vitest", message=message, path=PurePosixPath(path)),
    ))


def vitest(files: Iterable[VitestFile], *, root: str) -> FrozenList[Finding]:
    return FrozenList(
        finding for file in files for finding in test_file(root, file=file)
    )


def survivor(path: str, *, mutant: StrykerMutant, fate: str) -> Finding:
    replacement = first_line(mutant.replacement)
    return Finding(
        rule=f"stryker/{mutant.status}",
        message=f"{mutant.mutator_name} mutant {fate}"
        + (f": {replacement}" if replacement else ""),
        path=PurePosixPath(path),
        line=mutant.location.start.line,
    )
