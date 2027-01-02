import os
import sys
from io import StringIO
from itertools import chain
from json import dumps
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Final, Never, Protocol, final
lazy from collections.abc import Callable, Iterable, Iterator

import pygit2
import std.record
from checks.plan.declaration import Finished, Invocation, Tools
from checks.plan.host import Shell
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.plan.stream import RunResult
from checks.runtime import package
from checks.runtime.payloads import AstGrepRecord
from std.codec import Json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Steps, do
lazy from checks.base.pins import PinName, Pins

from checks import cli
from standards_testkit.catalogued import NO_RECORDS, Recorded
from standards_testkit.helpers import PINS, STANDARDS, decode_json, ok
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
class RuleReports:
    names: FrozenList[str]
    select: Callable[[Iterable[Recorded], str], Recorded]


@final
@std.record.stateful
class Recorder:
    laid: Callable[[Case], OrderedMapping[str, str]]
    folder: Path
    outputs: FrozenOrderedDict[str, FrozenList[PinName]]
    tools: Tools
    projections: FrozenOrderedDict[str, RuleReports]
    prepare: Callable[[Path], None] = unprepared
    writers: FrozenOrderedDict[str, str] = FrozenOrderedDict()


def decoded(text: str) -> Recording:
    found = ok(Json(Recording).parse(text))
    if (found.outputs and not found.tools) or any(
        not version.strip() for version in found.tools.values()
    ):
        message = "recorded tool output has no tool version; fix: refresh the recording with its tool versions"
        raise ValueError(message)
    return found


def run_logs(output: str) -> str:
    [logs] = (
        ok(Json(RunResult).parse(line)).logs
        for line in output.splitlines()
        if line.endswith('"record":"run"}')
    )
    return logs


def loaded(path: Path) -> Recording:
    return decoded(path.read_text(encoding="utf-8"))


def recorded(folder: Path, *, name: str) -> FrozenOrderedDict[str, Recorded]:
    found = (loaded(path).outputs for path in folder.glob(f"{name}{SUFFIX}"))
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

    @do
    def run(self, invocation: Invocation) -> Steps[Finished, Never]:
        done = yield from self.watched.run(invocation)
        names = FrozenList.of(named((*invocation.argv, invocation.output)))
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
    return printed | FrozenOrderedDict.of_pairs(
        (name, done.status) for names, done in seen for name in names
    )


def written_by(
    statuses: Statuses,
    *,
    writers: OrderedMapping[str, str],
) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict.of_pairs(
        statuses.items()
    ) | FrozenOrderedDict.of_pairs(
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
            checks=FrozenList(check),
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
    current = FrozenOrderedDict.of(statuses)
    changes = FrozenList.of(edited(current, kinds=EDITS))
    untouched(changes)


def written(
    names: Iterable[str],
    *,
    logs: Path,
) -> Iterator[tuple[str, bytes]]:
    return (
        (name, (logs / name).read_bytes())
        for name in names
        if (logs / name).is_file()
    )


def checked_status(report: Recorded, *, expected: int) -> None:
    if report.status != expected:
        message = f"producer exited with {report.status}, diagnostics explain status {expected}"
        raise ValueError(message)


def matches_of(report: Recorded) -> FrozenList[tuple[str, AstGrepRecord]]:
    items = FrozenList.of(
        (line, decode_json(line, schema=AstGrepRecord))
        for line in report.text.splitlines()
    )
    checked_status(
        report,
        expected=1
        if any(item.get("severity") == "error" for _, item in items)
        else 0,
    )
    return items


def stable_match(line: str) -> str:
    fields = ok(Json.parse(line))
    return dumps(fields, sort_keys=True, separators=(",", ":"))


def ast_grep(reports: Iterable[Recorded], rule: str) -> Recorded:
    selected = FrozenList.of(
        (line, item)
        for report in reports
        for line, item in matches_of(report)
        if item.get("ruleId") == rule
    )
    return Recorded(
        text="".join(f"{stable_match(line)}\n" for line, _ in selected),
        status=1
        if any(item.get("severity") == "error" for _, item in selected)
        else 0,
    )


def isolated(
    recording: Recording,
    *,
    case: Case,
    projection: RuleReports | None,
) -> Recording:
    if case.check == case.rule:
        return recording
    if projection is None:
        if recording.outputs:
            message = f"no report selection declared for {case.rule} under {case.check}"
            raise ValueError(message)
        return recording
    primary, *_ = projection.names
    if primary not in recording.outputs:
        message = f"no {primary} report for {case.rule}"
        raise ValueError(message)
    result = projection.select(recording.outputs.values(), case.rule)
    return Recording(
        tools=recording.tools,
        outputs=FrozenOrderedDict.of({primary: result}),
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
    output = run_check(project, check=case.check, tools=watch.tools())
    logs = Path(output)
    unchanged(project)
    places = FrozenOrderedDict.of({
        str(logs.resolve()): LOGS,
        str(logs): LOGS,
        str(project.resolve()): PROJECT,
        str(project): PROJECT,
    })
    projection = (
        recorder.projections.get(case.check)
        if case.rule != case.check
        else None
    )
    names = projection.names if projection else recorder.outputs.keys()
    raw = FrozenOrderedDict.of_pairs(written(names, logs=logs))
    captured = statuses_of(watch.seen, texts=raw.items())
    statuses = written_by(captured, writers=recorder.writers)
    texts = FrozenOrderedDict.of_pairs(
        (name, portable(data.decode(), places=places))
        for name, data in raw.items()
    )
    produced = ok(
        recording_of(
            texts,
            statuses=statuses,
            outputs=recorder.outputs,
            versions=PINS,
        )
    )
    selected = isolated(produced, case=case, projection=projection)
    return f"{ok(encoded(selected))}\n"


def record(
    recorder: Recorder,
    *,
    cases: Iterable[Case],
    scratch: Path,
    run_check: CheckRun,
) -> FrozenList[str]:
    chosen = FrozenOrderedDict.of_pairs(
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
    return FrozenList.of(chosen)
