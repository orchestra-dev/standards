from hashlib import sha256
from json import dumps
from pathlib import Path
lazy from collections.abc import Iterable, Iterator

import std.files
from checks.runtime.cache import cache_root
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import Effect, Steps, do
lazy from checks.base.mutation import RecordedCoverage
lazy from checks.plan.declaration import Context

from standards_python.languages.files import canonical
from standards_python.languages.mutmut_coverage_runner import (
    VERSION,
    Coverage,
    RecordedManifest,
    ranked,
    read_dynamic,
    recorded_cache_path,
)
lazy from standards_python.languages.coverage_context import (
    CACHE_FORMAT,
    coverage_context_stamp,
)
lazy from standards_python.languages.mutation_fates import (
    CoverageProvider,
    MutationWork,
)


def cache_path(context: Context, *, unmutated: Iterable[str]) -> Path:
    stamp = coverage_context_stamp(context)
    if stamp is None:
        return context.logs / f"{CACHE_FORMAT}.json"
    key = sha256(dumps((stamp, (*unmutated,))).encode()).hexdigest()
    return cache_root(context.environment) / CACHE_FORMAT / f"{key}.json"


def effective_coverage(
    context: Context,
    *,
    unmutated: Iterable[str],
) -> Iterator[tuple[str, FrozenList[str]]] | None:
    return coverage_members(cache_path(context, unmutated=unmutated))


def recorded_membership(
    context: Context,
    *,
    unmutated: Iterable[str],
) -> Iterator[tuple[str, FrozenList[str]]] | None:
    cache = cache_path(context, unmutated=unmutated)
    return coverage_members(recorded_cache_path(cache))


def coverage_members(
    path: Path,
) -> Iterator[tuple[str, FrozenList[str]]] | None:
    match read_dynamic(path):
        case None:
            return None
        case data:
            return (
                (name, FrozenList.of(tests))
                for name, tests in data.get("tests").items()
            )


@do
def mutation_coverage(
    work: MutationWork,
    *,
    path: Path,
    context: Context,
    unmutated: Iterable[str],
) -> Steps[str | None, OSError]:
    if work.coverage_provider is CoverageProvider.MUTMUT:
        return None
    cache = cache_path(context, unmutated=unmutated)
    recorded = complete_recording(work)
    document = Coverage(
        version=VERSION,
        tests=FrozenOrderedDict.of_pairs(
            (
                name,
                FrozenList.of(
                    recorded_priorities(work, name=name, recorded=recorded)
                ),
            )
            for name in work.selected
        ),
        native_cache=str(cache),
        recorded=recorded_manifest(recorded),
        discover=False,
    )
    request = yield from write_request(document, path=path)
    return request


def complete_recording(work: MutationWork) -> RecordedCoverage | None:
    candidate = work.plan.recorded
    if candidate is not None and all(
        name in candidate.tests for name in work.selected
    ):
        return candidate
    return None


@do
def write_request(document: Coverage, *, path: Path) -> Steps[str, OSError]:
    payload = dumps(document, default=dict).encode("utf-8")
    yield from (payload >> std.files.write(bytes) >> path)
    resolved = yield from canonical(path)
    return str(resolved)


def recorded_manifest(
    recorded: RecordedCoverage | None,
) -> RecordedManifest | None:
    match recorded:
        case None:
            return None
        case found:
            return RecordedManifest(
                collected=FrozenList.of(found.collected), profile=found.profile
            )


def recorded_priorities(
    work: MutationWork,
    *,
    name: str,
    recorded: RecordedCoverage | None,
) -> Iterator[tuple[str, int]]:
    candidates = work.plan.coverage.get(name, ())
    if recorded is None:
        return iter(candidates)
    ranking = FrozenOrderedDict.of_pairs(candidates)
    return (
        (test, priority)
        for test in recorded.tests.get(name, ())
        for priority, _ in (ranked(test, ranking=ranking),)
    )


def coverage_discovery(
    context: Context,
    *,
    path: Path,
    unmutated: Iterable[str],
) -> Effect[str, OSError]:
    cache = cache_path(context, unmutated=unmutated)
    return write_request(
        Coverage(
            version=VERSION,
            tests=FrozenOrderedDict[str, FrozenList[tuple[str, int]]](),
            native_cache=str(cache),
            recorded=None,
            discover=True,
        ),
        path=path,
    )
