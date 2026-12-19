from hashlib import sha256
from json import dumps
from pathlib import Path
lazy from collections.abc import Iterable, Iterator

from checks.runtime.cache import cache_root
from std.collections import FrozenList, FrozenOrderedDict
from std.files import write_bytes
from std.result import raised
from std.runtime import run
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
    return coverage_members(
        recorded_cache_path(cache_path(context, unmutated=unmutated))
    )


def coverage_members(
    path: Path,
) -> Iterator[tuple[str, FrozenList[str]]] | None:
    match read_dynamic(path):
        case None:
            return None
        case data:
            return (
                (name, FrozenList(tests))
                for name, tests in data.get("tests").items()
            )


def mutation_coverage(
    work: MutationWork,
    *,
    path: Path,
    context: Context,
    unmutated: Iterable[str],
) -> str | None:
    if work.coverage_provider is CoverageProvider.MUTMUT:
        return None
    cache = cache_path(context, unmutated=unmutated)
    recorded = complete_recording(work)
    document = Coverage(
        version=VERSION,
        tests=FrozenOrderedDict(
            (
                name,
                FrozenList(
                    recorded_priorities(work, name=name, recorded=recorded)
                ),
            )
            for name in work.selected
        ),
        native_cache=str(cache),
        recorded=recorded_manifest(recorded),
        discover=False,
    )
    return write_request(document, path=path)


def complete_recording(work: MutationWork) -> RecordedCoverage | None:
    candidate = work.plan.recorded
    if candidate is not None and all(
        name in candidate.tests for name in work.selected
    ):
        return candidate
    return None


def write_request(document: Coverage, *, path: Path) -> str:
    payload = dumps(document, default=dict).encode("utf-8")
    return raised(
        run(
            write_bytes(path, payload) >> canonical(path) >> str,
            core_limit=1,
        )
    )


def recorded_manifest(
    recorded: RecordedCoverage | None,
) -> RecordedManifest | None:
    match recorded:
        case None:
            return None
        case found:
            return RecordedManifest(
                collected=FrozenList(found.collected), profile=found.profile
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
    ranking = FrozenOrderedDict(candidates)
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
) -> str:
    return write_request(
        Coverage(
            version=VERSION,
            tests=FrozenOrderedDict[str, FrozenList[tuple[str, int]]](),
            native_cache=str(cache_path(context, unmutated=unmutated)),
            recorded=None,
            discover=True,
        ),
        path=path,
    )
