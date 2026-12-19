import os
import sys
from io import StringIO
from itertools import chain
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Final, Protocol, final
lazy from collections.abc import Callable, Iterable, Iterator

import pygit2
import std.record
from checks import cli
from checks.plan.declaration import Finished, Invocation, Tools
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.runtime import package
from checks.runtime.shell import Shell
from checks.runtime.stream import RunResult
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
lazy from checks.base.pins import PinName, Pins

from standards_testkit.catalogued import NO_RECORDS, Recorded
from standards_testkit.helpers import PINS, STANDARDS, ok
from standards_testkit.recorded import (
    LOGS,
    PROJECT,
    Recording,
    edited,
    encoded,
    named,
    portable,
    recording_of,
    stale_pins,
    untouched,
)
from standards_testkit.worktrees import tracked, write
lazy from standards_testkit.catalogued import Case

SUFFIX: Final = ".json"
EDITS: Final = (
    pygit2.enums.FileStatus.WT_MODIFIED
    | pygit2.enums.FileStatus.WT_DELETED
    | pygit2.enums.FileStatus.WT_TYPECHANGE
)

type Statuses = OrderedMapping[str, int]
type Watched = OrderedSequence[tuple[FrozenList[str], Finished]]


class CheckRun(Protocol):
    @staticmethod
    def __call__(project: Path, /, *, check: str, tools: Tools) -> str: ...


def unprepared(_: Path) -> None:
    return None


@final
@std.record.stateful
class Recorder:
    laid: Callable[[Case], OrderedMapping[str, str]]
    folder: Path
    outputs: FrozenOrderedDict[str, FrozenList[PinName]]
    tools: Tools
    prepare: Callable[[Path], None] = unprepared
    writers: FrozenOrderedDict[str, str] = FrozenOrderedDict()


def decoded(text: str) -> Recording:
    found = ok(json.decode(text) >> as_type[Recording])
    if (found.outputs and not found.tools) or any(
        not version.strip() for version in found.tools.values()
    ):
        message = "recorded tool output has no tool version; fix: refresh the recording with its tool versions"
        raise ValueError(message)
    return found


def run_logs(output: str) -> str:
    (logs,) = (
        ok(json.decode(line) >> as_type[RunResult]).logs
        for line in output.splitlines()
        if line.endswith('"record":"run"}')
    )
    return logs


def outputs_of(recording: Recording) -> Iterator[tuple[str, Recorded]]:
    return (
        (name, Recorded(output=output.text, status=output.status))
        for name, output in recording.outputs.items()
    )


def loaded(path: Path) -> Recording:
    return decoded(path.read_text(encoding="utf-8"))


def recorded(folder: Path, *, name: str) -> FrozenOrderedDict[str, Recorded]:
    found = (
        FrozenOrderedDict(outputs_of(loaded(path)))
        for path in folder.glob(f"{name}{SUFFIX}")
    )
    return next(found, NO_RECORDS)


def stale(folder: Path, *, versions: Pins, command: str) -> Iterator[str]:
    return chain.from_iterable(
        stale_pins(
            path.name,
            recording=loaded(path),
            versions=versions,
            command=command,
        )
        for path in sorted(folder.glob(f"*{SUFFIX}"))
    )


@final
class Watch:
    __slots__: tuple[str, ...] = ("seen", "watched")

    def __init__(self, tools: Tools) -> None:
        self.watched = tools
        self.seen = FrozenList[tuple[FrozenList[str], Finished]]()

    def run(self, invocation: Invocation) -> Finished:
        done = self.watched.run(invocation)
        names = FrozenList(named((*invocation.argv, invocation.output)))
        self.seen += ((names, done),)
        return done

    def tools(self) -> Tools:
        return Tools(run=self.run, locate=self.watched.locate)


def statuses_of(
    seen: Watched,
    *,
    texts: Iterable[tuple[str, bytes]],
) -> FrozenOrderedDict[str, int]:
    printed = FrozenOrderedDict.of({
        name: done.status
        for name, text in texts
        for _, done in seen
        if text and done.stdout == text
    })
    return printed | FrozenOrderedDict(
        (name, done.status) for names, done in seen for name in names
    )


def written_by(
    statuses: Statuses,
    *,
    writers: OrderedMapping[str, str],
) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict(statuses.items()) | FrozenOrderedDict(
        (name, status)
        for name, writer in writers.items()
        if (status := statuses.get(writer)) is not None
    )


def check_run(language: str) -> CheckRun:
    def run_check(project: Path, *, check: str, tools: Tools) -> str:
        printed = StringIO()
        part = Part(
            language=language,
            path=PurePosixPath(project),
            checks=FrozenList((check,)),
        )
        shell = Shell(
            folder=project,
            environment=FrozenOrderedDict.of(os.environ),
            tools=tools,
            home=STANDARDS,
            languages=FrozenOrderedDict.of(package.languages()),
            clock=monotonic,
            write=printed.write,
            tell=sys.stderr.write,
        )
        _ = cli.checked(
            part,
            selection=Selection(checks=part.checks),
            shell=shell,
            pins=PINS,
        )
        return run_logs(printed.getvalue())

    return run_check


def unchanged(project: Path) -> None:
    statuses = pygit2.Repository(str(project)).status()
    untouched(FrozenList(edited(FrozenOrderedDict.of(statuses), kinds=EDITS)))


def written(recorder: Recorder, *, logs: Path) -> Iterator[tuple[str, bytes]]:
    files = FrozenList(
        (name, (logs / name).read_bytes())
        for name in recorder.outputs
        if (logs / name).is_file()
    )
    return iter(files)


def logged(recorder: Recorder, *, logs: Path) -> Iterator[tuple[str, str]]:
    return (
        (name, text.decode(errors="replace"))
        for name, text in written(recorder, logs=logs)
    )


def made(
    recorder: Recorder,
    *,
    case: Case,
    project: Path,
    run_check: CheckRun,
) -> str:
    write(project, files=recorder.laid(case))
    _ = pygit2.init_repository(str(project))
    tracked(project)
    recorder.prepare(project)
    watch = Watch(recorder.tools)
    logs = Path(run_check(project, check=case.check, tools=watch.tools()))
    unchanged(project)
    places = FrozenOrderedDict.of({
        str(logs.resolve()): LOGS,
        str(logs): LOGS,
        str(project.resolve()): PROJECT,
        str(project): PROJECT,
    })
    texts = FrozenOrderedDict(
        (name, portable(text, places=places))
        for name, text in logged(recorder, logs=logs)
    )
    versions = PINS
    statuses = written_by(
        statuses_of(watch.seen, texts=written(recorder, logs=logs)),
        writers=recorder.writers,
    )
    return encoded(
        ok(
            recording_of(
                texts,
                statuses=statuses,
                outputs=recorder.outputs,
                versions=versions,
            ),
        ),
    )


def record(
    recorder: Recorder,
    *,
    cases: Iterable[Case],
    scratch: Path,
    run_check: CheckRun,
) -> FrozenList[str]:
    chosen = FrozenOrderedDict(
        (case.record, case) for case in cases if case.record
    )
    write(
        recorder.folder,
        files=FrozenOrderedDict.of({
            f"{name}{SUFFIX}": made(
                recorder,
                case=case,
                project=scratch / name / "project",
                run_check=run_check,
            )
            for name, case in chosen.items()
        }),
    )
    return FrozenList(chosen)
