import os
from asyncio import to_thread
from dataclasses import replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final, Never, final
lazy from collections.abc import Iterable

from checks.base.mutation import RecordedCoverage
from checks.runtime.cache import cache_root
from checks.runtime.git import worktree
from librarian.core.grouping import group
from std.codec import as_type, json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Scope, Steps, catching, do, effect, entered, threaded
from std.record import stateful
from std.result import Ok, Result, value
lazy from checks.base.mutation import Candidate
lazy from checks.plan.declaration import Context

from standards_python.languages.coverage_context import (
    coverage_context_stamp,
)
from standards_python.languages.files import read_regular, regular, source_text
from standards_python.languages.pytest_recording_data import (
    RECORDING_CHECKOUT,
    RECORDING_OUTPUT,
    RECORDING_TREE,
    RECORDING_VERSION,
    TestRecording,
)
lazy from standards_python.languages.hermetic import PythonTree

PLUGIN: Final = "standards_python.pytest_recording"


def witness_of(context: Context, *, stamp: str) -> Path:
    return (
        cache_root(context.environment)
        / "pytest-recording-v1"
        / f"{stamp}.json"
    )


def stamp_now(context: Context) -> str | None:
    return coverage_context_stamp(
        replace(context, snapshot=worktree(context.project))
    )


@catching(OSError)
async def staging(parent: Path) -> None:
    await to_thread(parent.mkdir, parents=True, exist_ok=True)


@final
@stateful
class RecordingRun:
    tree: PythonTree
    arguments: FrozenList[str]
    log: Path

    def called(self, *, output: Path | None = None) -> int:
        if output is None:
            return self.tree.pytest(self.arguments, log=self.log).status
        return self.tree.pytest(
            ("-p", PLUGIN, *self.arguments),
            log=self.log,
            paths=(Path(__file__).parent.parent.parent,),
            env=FrozenOrderedDict.of({
                RECORDING_CHECKOUT: str(self.tree.checkout),
                RECORDING_TREE: str(self.tree.run.root),
                RECORDING_OUTPUT: str(output),
            }),
        ).status


@effect
async def run_recording(
    staged: Path | None,
    *,
    request: RecordingRun,
    destination: Path,
    stamp: str,
) -> Result[int, Never]:
    if staged is None:
        return await threaded(request.called)
    output = staged / "recording.json"
    status = value(await threaded(partial(request.called, output=output)))
    if (
        status == 0
        and value(await regular(output))
        and value(await threaded(partial(stamp_now, request.tree.context)))
        == stamp
    ):
        _ = await threaded(
            partial(os.replace, output, destination), catching=OSError
        )
    return Ok(status)


@do
def recording_run(
    tree: PythonTree,
    *,
    arguments: Iterable[str],
    log: Path,
) -> Steps[int, Never, Scope]:
    request = RecordingRun(
        tree=tree,
        arguments=FrozenList(arguments),
        log=log,
    )
    context = tree.context
    stamp = yield from threaded(partial(coverage_context_stamp, context))
    if (
        stamp is None
        or (yield from threaded(partial(stamp_now, context))) != stamp
    ):
        status = yield from threaded(request.called)
        return status
    destination = witness_of(context, stamp=stamp)
    parent = destination.parent
    temporary = entered(
        partial(TemporaryDirectory, dir=parent), catching=OSError
    )
    staged = (staging(parent) >> temporary >> Path) | Ok(None)
    folder = yield from staged
    recorded = yield from run_recording(
        folder,
        request=request,
        destination=destination,
        stamp=stamp,
    )
    return recorded


@do
def recorded_coverage(
    context: Context,
    candidates: Iterable[Candidate],
) -> Steps[RecordedCoverage | None, OSError]:
    stamp = yield from threaded(partial(coverage_context_stamp, context))
    if stamp is None:
        return None
    payload = yield from read_regular(witness_of(context, stamp=stamp))

    if payload is None:
        return None
    decoded = json.decode(source_text(payload)) >> as_type[TestRecording]
    match decoded:
        case Ok(recording) if recording.version == RECORDING_VERSION:
            cases = recording.cases
        case _:
            return None
    selected = FrozenList(candidates)
    targets = FrozenOrderedSet(candidate.scope for candidate in selected)
    hits = group(
        FrozenList(
            (symbol, test)
            for test, symbols in cases.items()
            for symbol in symbols
            if symbol in targets
        )
    )
    return RecordedCoverage(
        profile=decoded.value.profile,
        collected=FrozenOrderedSet(cases),
        tests=FrozenOrderedDict(
            (
                candidate.key,
                FrozenList(hits.get(candidate.scope, ())),
            )
            for candidate in selected
        ),
    )
