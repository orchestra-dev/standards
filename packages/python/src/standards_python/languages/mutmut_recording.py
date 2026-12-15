from contextlib import suppress
from dataclasses import replace
from os import pathsep
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final
lazy from collections.abc import Iterable

from checks.base.mutation import RecordedCoverage
from checks.runtime.cache import cache_root
from checks.runtime.git import worktree
from checks.runtime.process import appended
from librarian.core.grouping import group
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    ReadableCollection,
)
from std.decode import decoded_json
from std.result import Ok
lazy from checks.base.mutation import Candidate
lazy from checks.plan.declaration import Context

from standards_python.languages.coverage_context import coverage_context_stamp
from standards_python.languages.pytest_recording_data import (
    RECORDING_OUTPUT,
    RECORDING_VERSION,
    TestRecording,
)
from standards_python.rules.commands import HYPOTHESIS_PLUGIN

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


def staging(parent: Path) -> TemporaryDirectory[str] | None:
    with suppress(OSError):
        parent.mkdir(parents=True, exist_ok=True)
        return TemporaryDirectory(dir=parent)
    return None


def recording_run(
    context: Context,
    *,
    prefix: Iterable[str],
    arguments: Iterable[str],
    log: str,
) -> int:
    stamp = coverage_context_stamp(context)
    if stamp is None or stamp_now(context) != stamp:
        return appended(
            context,
            argv=(*prefix, *arguments),
            log=log,
            env=pytest_environment(context),
        )
    destination = witness_of(context, stamp=stamp)
    temporary = staging(destination.parent)
    if temporary is None:
        return appended(
            context,
            argv=(*prefix, *arguments),
            log=log,
            env=pytest_environment(context),
        )
    with temporary as staged:
        output = Path(staged, "recording.json")
        status = appended(
            context,
            argv=(*prefix, "-p", PLUGIN, *arguments),
            log=log,
            env=pytest_environment(context, output=output),
        )
        if status == 0 and output.is_file() and stamp_now(context) == stamp:
            with suppress(OSError):
                _ = output.replace(destination)
        return status


def recorded_coverage(
    context: Context, candidates: ReadableCollection[Candidate]
) -> RecordedCoverage | None:
    stamp = coverage_context_stamp(context)
    if stamp is None:
        return None
    path = witness_of(context, stamp=stamp)
    if not path.is_file():
        return None
    decoded = decoded_json(path.read_text(encoding="utf-8"), TestRecording)
    if (
        not isinstance(decoded, Ok)
        or decoded.value.version != RECORDING_VERSION
    ):
        return None
    cases = decoded.value.cases
    targets = FrozenOrderedSet(candidate.scope for candidate in candidates)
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
            for candidate in candidates
        ),
    )
