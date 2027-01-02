from pathlib import Path
from typing import Final, Never, final
lazy from collections.abc import Iterable

import std.files
from checks.base.mutation import RecordedCoverage
from checks.runtime.cache import cache_root
from checks.runtime.git import worktree
from std import blocking
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.consumers import related
from std.effect import Effect, Scope, Steps, do
from std.record import amend, stateful, to
from std.result import Ok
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


def current_stamp(context: Context) -> str | None:
    snapshot = worktree(context.project)
    return coverage_context_stamp(
        amend(context, to(Context, snapshot=snapshot))
    )


@blocking.step
def unchanged_stamp(context: Context) -> str | None:
    stamp = coverage_context_stamp(context)
    return stamp if stamp == current_stamp(context) else None


@blocking.step
def recorded_witness(context: Context) -> Path | None:
    stamp = coverage_context_stamp(context)
    return witness_of(context, stamp=stamp) if stamp is not None else None


@final
@stateful
class RecordingRun:
    tree: PythonTree
    arguments: FrozenList[str]
    log: Path

    @do
    def called(self, *, output: Path | None = None) -> Steps[int, Never]:
        if output is None:
            done = yield from self.tree.pytest(self.arguments, log=self.log)
            return done.status
        done = yield from self.tree.pytest(
            ("-p", PLUGIN, *self.arguments),
            log=self.log,
            paths=(Path(__file__).parent.parent.parent,),
            env=FrozenOrderedDict.of({
                RECORDING_CHECKOUT: str(self.tree.checkout),
                RECORDING_TREE: str(self.tree.run.root),
                RECORDING_OUTPUT: str(output),
            }),
        )
        return done.status


@do
def run_recording(
    staged: Path | None,
    *,
    request: RecordingRun,
    destination: Path,
    stamp: str,
) -> Steps[int, Never]:
    if staged is None:
        status = yield from request.called()
        return status
    output = staged / "recording.json"
    recorded = yield from request.called(output=output)
    if (
        recorded == 0
        and (yield from regular(output))
        and (yield from (request.tree.context >> unchanged_stamp)) == stamp
    ):
        _ = yield from std.files.renamed(output, to=destination).merged()
    return recorded


@do
def recording_run(
    tree: PythonTree,
    *,
    arguments: Iterable[str],
    log: Path,
) -> Steps[int, Never, Scope]:
    request = RecordingRun(
        tree=tree,
        arguments=FrozenList.of(arguments),
        log=log,
    )
    context = tree.context
    stamp = yield from (context >> unchanged_stamp)
    if stamp is None:
        status = yield from request.called()
        return status
    destination = witness_of(context, stamp=stamp)
    parent = destination.parent

    def temporary_name(_: None) -> Effect[Path, OSError, Scope]:
        return std.files.temp_directory(inside=parent)

    staged = (parent >> std.files.ensured_directory >> temporary_name) | Ok(
        None
    )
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
    witness = yield from (context >> recorded_witness)
    if witness is None:
        return None
    payload = yield from read_regular(witness)
    if payload is None:
        return None
    decoded = Json(TestRecording).parse(source_text(payload))
    match decoded:
        case Ok(recording) if recording.version == RECORDING_VERSION:
            cases = recording.cases
        case _:
            return None
    selected = FrozenList.of(candidates)
    targets = FrozenOrderedSet.of(candidate.scope for candidate in selected)
    hits = (
        FrozenList.of(
            (symbol, test)
            for test, symbols in cases.items()
            for symbol in symbols
            if symbol in targets
        )
        ^ related()
    )
    return RecordedCoverage(
        profile=decoded.value.profile,
        collected=FrozenOrderedSet.of(cases),
        tests=FrozenOrderedDict.of_pairs(
            (
                candidate.key,
                FrozenList.of(hits.get(candidate.scope, ())),
            )
            for candidate in selected
        ),
    )
