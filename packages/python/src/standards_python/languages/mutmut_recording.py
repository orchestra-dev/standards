import os
from asyncio import to_thread
from dataclasses import replace
from functools import partial
from os import pathsep
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final, Never, final
lazy from collections.abc import Iterable

from checks.base.mutation import RecordedCoverage
from checks.runtime.cache import cache_root
from checks.runtime.git import worktree
from checks.runtime.process import appended
from librarian.core.grouping import group
from std.codec import as_type, json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import catching, effect, entered, threaded
from std.record import stateful
from std.result import Ok, Result, raised, value
from std.runtime import run
lazy from checks.base.mutation import Candidate
lazy from checks.plan.declaration import Context

from standards_python.languages.coverage_context import (
    HYPOTHESIS_PLUGIN,
    coverage_context_stamp,
)
from standards_python.languages.files import read_regular, regular, source_text
from standards_python.languages.pytest_recording_data import (
    RECORDING_OUTPUT,
    RECORDING_VERSION,
    TestRecording,
)

PLUGIN: Final = "standards_python.languages.pytest_recording"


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


def pytest_environment(
    context: Context, *, output: Path | None = None
) -> FrozenOrderedDict[str, str]:
    profile = str(Path(HYPOTHESIS_PLUGIN).parent)
    recorder = (
        str(Path(__file__).parent.parent.parent) if output is not None else ""
    )
    paths = pathsep.join(
        filter(
            None,
            (
                profile,
                recorder,
                context.environment.get("PYTHONPATH", ""),
            ),
        )
    )
    environment = FrozenOrderedDict.of({"PYTHONPATH": paths})
    if output is None:
        return environment
    return environment | FrozenOrderedDict.of({RECORDING_OUTPUT: str(output)})


@catching(OSError)
async def staging(parent: Path) -> None:
    await to_thread(parent.mkdir, parents=True, exist_ok=True)


@final
@stateful
class RecordingRun:
    context: Context
    prefix: FrozenList[str]
    arguments: FrozenList[str]
    log: Path

    def called(self, *, output: Path | None = None) -> int:
        plugin = ("-p", PLUGIN) if output is not None else ()
        return appended(
            self.context,
            argv=(*self.prefix, *plugin, *self.arguments),
            log=self.log,
            env=pytest_environment(self.context, output=output),
        )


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
        and value(await threaded(partial(stamp_now, request.context))) == stamp
    ):
        _ = await threaded(
            partial(os.replace, output, destination), catching=OSError
        )
    return Ok(status)


def recording_run(
    context: Context,
    *,
    prefix: Iterable[str],
    arguments: Iterable[str],
    log: Path,
) -> int:
    request = RecordingRun(
        context=context,
        prefix=FrozenList(prefix),
        arguments=FrozenList(arguments),
        log=log,
    )
    stamp = coverage_context_stamp(context)
    if stamp is None or stamp_now(context) != stamp:
        return request.called()
    destination = witness_of(context, stamp=stamp)
    parent = destination.parent
    temporary = entered(
        partial(TemporaryDirectory, dir=parent), catching=OSError
    )
    staged = (staging(parent) >> temporary >> Path) | Ok(None)
    return raised(
        run(
            staged
            >> partial(
                run_recording,
                request=request,
                destination=destination,
                stamp=stamp,
            ),
            core_limit=1,
        )
    )


def recorded_coverage(
    context: Context, candidates: Iterable[Candidate]
) -> RecordedCoverage | None:
    stamp = coverage_context_stamp(context)
    payload = (
        raised(
            run(read_regular(witness_of(context, stamp=stamp)), core_limit=1)
        )
        if stamp is not None
        else None
    )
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
