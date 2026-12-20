import os
from contextlib import suppress
from enum import Enum, auto
from importlib.metadata import version
from json import dumps, loads
from pathlib import Path
from sys import float_info
from tempfile import NamedTemporaryFile
from time import process_time
from typing import (
    Final,
    NamedTuple,
    Protocol,
    TypedDict,
    TypeGuard,
    Unpack,
    cast,
    final,
)
lazy from collections.abc import Callable, Iterable, Iterator

lazy import pytest
lazy from mutmut import __main__
lazy from mutmut.__main__ import CatchOutput
lazy from mutmut.configuration import config
lazy from mutmut.mutation.data import SourceFileMutationData
lazy from mutmut.mutation.trampoline import (
    set_dependency_tracking_depth,
    set_mutant_under_test,
)
lazy from mutmut.runners.harness import PytestRunner
lazy from mutmut.state import state
lazy from mutmut.stats import save_stats
lazy from mutmut.utils.format_utils import mangled_name_from_mutant_name
lazy from mutmut.workers.isolation import MutantRunner

VERSION: Final = 2
MUTMUT: Final = "3.10.0"
MUTANT: Final = "MUTANT_UNDER_TEST"
BAD_REQUEST: Final = "Malformed external mutmut coverage request"
BAD_TIMINGS: Final = "Missing or invalid external mutmut coverage timings"
BAD_ASSOCIATIONS: Final = "No discovered function key matches generated mutants"
MISSING_CACHE: Final = "Dynamic coverage was not stored"
BAD_SELECTION: Final = (
    "External mutmut coverage must name every selected mutant"
)
BAD_GENERATION: Final = (
    "Generated mutants differ from the external coverage selection"
)

type JsonValue = (
    str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
)
type TestPriority = tuple[str, int] | list[str | int]
type Mutants = tuple[
    list[tuple[SourceFileMutationData, str, int | None]],
    dict[str, SourceFileMutationData],
]


class TestsByName[T](Protocol):
    def __iter__(self) -> Iterator[str]: ...

    def items(self) -> Iterable[tuple[str, T]]: ...

    def values(self) -> Iterable[T]: ...


class Coverage(TypedDict, closed=True):
    version: int
    tests: TestsByName[Iterable[TestPriority]]
    native_cache: str | None
    recorded: RecordedManifest | None
    discover: bool


class RecordedManifest(TypedDict, closed=True):
    collected: Iterable[str]
    profile: str | None


class DynamicCoverage(TypedDict, closed=True):
    version: int
    tests: TestsByName[Iterable[str]]
    seconds: TestsByName[float]


class PytestOptions(TypedDict, total=False, extra_items=object):
    plugins: Iterable[object] | None


def selector(nodeid: str) -> str:
    path, separator, test = nodeid.partition("::")
    name, _, _ = test.partition("[")
    return path + separator + name


class Ranking(Protocol):
    def get(self, key: str, _default: int, /) -> int: ...


def ranked(node: str, *, ranking: Ranking) -> tuple[int, str]:
    path, _, _ = node.partition("::")
    test = selector(node)
    priority = ranking.get(test, ranking.get(path, 2))
    return ranking.get(node, priority), node


def ordered_tests(tests: Iterable[str], *, ranking: Ranking) -> Iterator[str]:
    def priority(node: str) -> tuple[int, str]:
        return ranked(node, ranking=ranking)

    return iter(sorted(tests, key=priority))


def compatible_pytest_args(arguments: Iterable[str]) -> bool:
    match (*arguments,):
        case []:
            return True
        case ["-p", "mutmut_killers" | "standards_hypothesis_runner", *rest]:
            return compatible_pytest_args(rest)
        case ["--hypothesis-profile", profile, *rest] if not profile.startswith(
            "-"
        ):
            return compatible_pytest_args(rest)
        case [option, *rest] if option.startswith("--hypothesis-profile="):
            return compatible_pytest_args(rest)
        case ["--standards-hypothesis-profile=mutation", *rest]:
            return compatible_pytest_args(rest)
        case _:
            return False


def read_json(path: Path) -> JsonValue:
    text = path.read_text(encoding="utf-8")
    return cast("JsonValue", loads(text))


def sequence_of(
    value: JsonValue,
    *,
    accepts: Callable[[JsonValue], bool],
) -> bool:
    return isinstance(value, list) and all(map(accepts, value))


def mapping_of(
    value: JsonValue,
    *,
    accepts: Callable[[JsonValue], bool],
) -> bool:
    return isinstance(value, dict) and all(
        test_id(name) and accepts(item) for name, item in value.items()
    )


def test_id(value: JsonValue) -> bool:
    return isinstance(value, str) and bool(value) and not value.startswith("-")


def test_ids(value: JsonValue) -> bool:
    return sequence_of(value, accepts=test_id)


def priority_pair(value: JsonValue) -> bool:
    match value:
        case [_, bool()]:
            return False
        case [str() as test, int() as rank]:
            return test_id(test) and rank in {0, 1, 2}
        case _:
            return False


def priorities_of(value: JsonValue) -> bool:
    return sequence_of(value, accepts=priority_pair)


def valid_manifest(value: JsonValue) -> bool:
    match value:
        case None:
            return True
        case {"collected": collected, "profile": str() | None, **extra}:
            return not extra and test_ids(collected)
        case _:
            return False


def valid_request(value: JsonValue) -> TypeGuard[Coverage]:
    match value:
        case {
            "version": int() as version_found,
            "tests": tests,
            "native_cache": str() | None,
            "recorded": recorded,
            "discover": bool(),
            **extra,
        }:
            return (
                version_found == VERSION
                and not extra
                and mapping_of(tests, accepts=priorities_of)
                and valid_manifest(recorded)
            )
        case _:
            return False


def consistent_request(data: Coverage) -> bool:
    tests, recorded = data.get("tests"), data.get("recorded")
    if data.get("discover"):
        return not tests and recorded is None and bool(data.get("native_cache"))
    return recorded is None or recorded_contains(recorded, tests=tests)


def recorded_contains(
    recorded: RecordedManifest,
    *,
    tests: TestsByName[Iterable[TestPriority]],
) -> bool:
    collected = frozendict.fromkeys(recorded.get("collected"))
    return all(
        entry.test in collected
        for items in tests.values()
        for entry in priority_entries(items)
    )


class Priority(NamedTuple):
    test: str
    rank: int


def priority_entries(items: Iterable[TestPriority]) -> Iterator[Priority]:
    for item in items:
        match item:
            case [str() as test, int() as rank]:
                yield Priority(test=test, rank=rank)
            case _:
                raise ValueError(BAD_REQUEST)


def read_coverage(path: Path, *, mutant_names: Iterable[str]) -> Coverage:
    raw = read_json(path)
    if valid_request(raw) and consistent_request(raw):
        if sorted(raw.get("tests")) == sorted(mutant_names):
            return raw
        raise ValueError(BAD_SELECTION)
    raise ValueError(BAD_REQUEST)


def duration(value: JsonValue) -> bool:
    match value:
        case bool():
            return False
        case int() | float() as seconds:
            return 0 <= seconds <= float_info.max
        case _:
            return False


def valid_timings(value: JsonValue) -> TypeGuard[TestsByName[float]]:
    return mapping_of(value, accepts=duration)


def read_timings(
    path: Path,
    *,
    tests: Iterable[str],
) -> Iterator[tuple[str, float]]:
    value = read_json(path)
    if not valid_timings(value) or any(test not in value for test in tests):
        raise ValueError(BAD_TIMINGS)
    return iter(value.items())


def profile_matches(path: Path, *, expected: str | None) -> bool:
    with suppress(FileNotFoundError, ValueError, RecursionError):
        found = read_json(path)
        return (found is None or isinstance(found, str)) and found == expected
    return False


def discover_stats(runner: MutantRunner) -> None:
    set_mutant_under_test("stats")
    os.environ.update((("PY_IGNORE_IMPORTMISMATCH", "1"),))
    set_dependency_tracking_depth(config().dependency_tracking_depth)
    started = process_time()
    with CatchOutput(spinner_title="Running stats") as capture:
        status = runner.collect_stats(())
        if status not in {
            pytest.ExitCode.OK,
            pytest.ExitCode.NO_TESTS_COLLECTED,
        }:
            capture.dump_output()
            reason = f"Mutation coverage discovery returned {status}"
            raise RuntimeError(reason)
    state().stats_time = process_time() - started


def load_recorded(priorities: TestsByName[Iterable[str]]) -> None:
    by_function = state().tests_by_mangled_function_name
    for mutant, tests in priorities.items():
        function = mangled_name_from_mutant_name(mutant)
        selected = set(tests)
        if by_function.setdefault(function, selected) != selected:
            reason = f"Conflicting test selections for {function}"
            raise ValueError(reason)


def valid_dynamic(value: JsonValue) -> TypeGuard[DynamicCoverage]:
    match value:
        case {
            "version": int() as found,
            "tests": tests,
            "seconds": seconds,
            **extra,
        }:
            return (
                found == VERSION
                and not extra
                and mapping_of(tests, accepts=test_ids)
                and mapping_of(seconds, accepts=duration)
            )
        case _:
            return False


def complete_dynamic(data: DynamicCoverage) -> bool:
    timings = data.get("seconds")
    return all(
        name in timings
        for tests in data.get("tests").values()
        for name in tests
    )


def read_dynamic(path: Path | None) -> DynamicCoverage | None:
    if path is None:
        return None
    with suppress(FileNotFoundError, ValueError, RecursionError):
        raw = read_json(path)
        if valid_dynamic(raw) and complete_dynamic(raw):
            return raw
    return None


def recorded_cache_path(path: Path) -> Path:
    return path.with_suffix(".recorded.json")


def load_dynamic(cached: DynamicCoverage) -> None:
    current = state()
    current.tests_by_mangled_function_name.update(
        (name, set(tests)) for name, tests in cached.get("tests").items()
    )
    current.duration_by_test.update(cached.get("seconds").items())


def store_recorded(path: Path) -> None:
    if prior := read_dynamic(path):
        current = state()
        for name, tests in prior.get("tests").items():
            _ = current.tests_by_mangled_function_name.setdefault(
                name, set(tests)
            )
        for test, seconds in prior.get("seconds").items():
            _ = current.duration_by_test.setdefault(test, seconds)
    store_dynamic(path)


def store_dynamic(path: Path) -> None:
    current = state()
    data = DynamicCoverage(
        version=VERSION,
        tests=current.tests_by_mangled_function_name,
        seconds=current.duration_by_test,
    )
    if not complete_dynamic(data):
        raise ValueError(BAD_TIMINGS)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as staging:
        _ = staging.write(dumps(data, default=sorted))
    _ = Path(staging.name).replace(path)


@final
class Timings:
    def __init__(self) -> None:
        self.seconds = dict[str, float]()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.seconds.update((
            (
                report.nodeid,
                self.seconds.get(report.nodeid, 0.0) + report.duration,
            ),
        ))

    def write(self, path: Path) -> None:
        _ = path.write_text(dumps(self.seconds), encoding="utf-8")


class CoverageRequest(Enum):
    DISCOVERY = auto()
    MUTANTS = auto()


@final
class CoverageRun:
    def __init__(self, path: Path, *, mutant_names: Iterable[str]) -> None:
        data = read_coverage(path, mutant_names=mutant_names)
        self.priorities = frozendict(**{
            name: frozendict(**{
                entry.test: entry.rank for entry in priority_entries(tests)
            })
            for name, tests in data.get("tests").items()
        })
        self.recorded = data.get("recorded")
        self.coverage_request = (
            CoverageRequest.DISCOVERY
            if data.get("discover")
            else CoverageRequest.MUTANTS
        )
        self.cache = (
            Path(cache)
            if (cache := data.get("native_cache")) is not None
            else None
        )
        self.timing_path = path.with_suffix(".timings.json")
        self.witness_path = path.with_suffix(".profile.json")
        self.timing_path.unlink(missing_ok=True)
        self.collect = __main__.collect_source_file_mutation_data
        self.forced_fail = __main__.run_forced_fail_test
        self.discovered = False
        self.from_recording = False
        self.scoped = False

    @property
    def tests(self) -> Iterable[str]:
        by_function = state().tests_by_mangled_function_name
        return (
            *sorted(
                frozendict.fromkeys(
                    test
                    for name in self.priorities
                    for test in by_function.get(
                        mangled_name_from_mutant_name(name), ()
                    )
                )
            ),
        )

    def confirmed_recording(self, runner: MutantRunner) -> bool:
        recorded = self.recorded
        options = config()
        if (
            recorded is None
            or options.pytest_add_cli_args_stats_run
            or options.pytest_add_cli_args_test_selection
            or not compatible_pytest_args(options.pytest_add_cli_args)
        ):
            return False
        set_mutant_under_test("list_all_tests")
        if sorted(runner.list_all_tests().ids) != sorted(
            recorded.get("collected")
        ):
            return False
        return profile_matches(
            self.witness_path, expected=recorded.get("profile")
        )

    def load(
        self,
        runner: MutantRunner,
        *,
        mutants_caught_by_type_checker: object = None,
        apply_config_invalidation: object = False,
        invalidate_stale_callers: object = True,
    ) -> None:
        _ = (
            mutants_caught_by_type_checker,
            apply_config_invalidation,
            invalidate_stale_callers,
        )
        state().stats_time = 0.0
        if cached := read_dynamic(self.cache):
            load_dynamic(cached)
        elif cached := self.read_scoped():
            self.scoped = True
            load_dynamic(cached)
        elif self.confirmed_recording(runner):
            self.from_recording = True
            self.scoped = True
            load_recorded(self.priorities)
        else:
            self.discover_native(runner)

    def read_scoped(self) -> DynamicCoverage | None:
        if (
            self.cache is None
            or self.coverage_request is CoverageRequest.DISCOVERY
        ):
            return None
        cached = read_dynamic(recorded_cache_path(self.cache))
        if cached is not None and all(
            mangled_name_from_mutant_name(name) in cached.get("tests")
            for name in self.priorities
        ):
            return cached
        return None

    def discover_native(self, runner: MutantRunner) -> None:
        if self.coverage_request is CoverageRequest.DISCOVERY:
            mutants, _ = self.collect(mutant_names=())
            if not mutants:
                self.finish_discovery()
        discover_stats(runner)
        self.discovered = True

    def finish_discovery(self) -> None:
        if self.cache is None:
            raise RuntimeError(MISSING_CACHE)
        store_dynamic(self.cache)
        raise SystemExit(0)

    def verify_mutants(self, *, mutant_names: Iterable[str]) -> Mutants:
        requested = (*mutant_names,)
        mutants, metadata = self.collect(mutant_names=sorted(requested))
        if self.coverage_request is CoverageRequest.MUTANTS and sorted(
            name for _, name, _ in mutants
        ) != sorted(self.priorities):
            raise ValueError(BAD_GENERATION)
        by_function = state().tests_by_mangled_function_name
        if self.discovered:
            self.store_discovered(metadata.values())
        if self.coverage_request is CoverageRequest.DISCOVERY:
            raise SystemExit(
                int(self.cache is None or not self.cache.is_file())
            )
        for name in requested:
            _ = by_function.setdefault(
                mangled_name_from_mutant_name(name), set()
            )
        return mutants, metadata

    def store_discovered(
        self,
        metadata: Iterable[SourceFileMutationData],
    ) -> None:
        by_function = state().tests_by_mangled_function_name
        if by_function and not any(
            mangled_name_from_mutant_name(name) in by_function
            for data in metadata
            for name in data.exit_code_by_key
        ):
            raise ValueError(BAD_ASSOCIATIONS)
        if self.cache is not None:
            store_dynamic(self.cache)

    def verify_runner(self, runner: MutantRunner) -> None:
        if tests := self.tests:
            if self.from_recording:
                state().duration_by_test.update(
                    read_timings(self.timing_path, tests=tests)
                )
            self.forced_fail(runner)
        if self.from_recording and self.cache is not None:
            store_recorded(recorded_cache_path(self.cache))
        if not self.scoped:
            save_stats()


@final
class ProfileWitness:
    def __init__(self, path: Path) -> None:
        self.path = path

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        profile = cast(
            "str | None",
            session.config.getoption("hypothesis_profile", default=None),
        )
        self.record(profile)

    def record(self, profile: str | None) -> None:
        _ = self.path.write_text(dumps(profile), encoding="utf-8")


def configure_pytest(coverage: CoverageRun) -> None:
    run = PytestRunner.run_tests
    clean = PytestRunner.run_clean_tests

    def prioritized(
        self: PytestRunner,
        *,
        mutant_name: str | None,
        tests: Iterable[str],
    ) -> int:
        ranking = coverage.priorities.get(mutant_name or "")
        selected = (
            ordered_tests(tests, ranking=ranking)
            if ranking is not None
            else sorted(tests)
        )
        return run(
            self,
            mutant_name=mutant_name,
            tests=selected,
        )

    def clean_candidates(self: PytestRunner, *, tests: Iterable[str]) -> int:
        return clean(self, tests=tests) if coverage.tests else 0

    def fail_candidates(self: PytestRunner) -> int:
        return self.run_tests(mutant_name=None, tests=coverage.tests)

    PytestRunner.run_tests = prioritized
    PytestRunner.run_clean_tests = clean_candidates
    PytestRunner.run_forced_fail = fail_candidates


def configure_collection(coverage: CoverageRun) -> None:
    execute = PytestRunner.execute_pytest

    def timed_clean(
        self: PytestRunner,
        params: list[str],
        **options: Unpack[PytestOptions],
    ) -> int:
        phase = os.environ.get(MUTANT)
        plugins = options.get("plugins") or ()
        if phase == "list_all_tests":
            return execute(
                self,
                params,
                plugins=(*plugins, ProfileWitness(coverage.witness_path)),
            )
        if not coverage.from_recording or phase or "--collect-only" in params:
            return execute(self, params, **options)
        timings = Timings()
        status = execute(self, params, plugins=(*plugins, timings))
        if status == 0:
            timings.write(coverage.timing_path)
        return status

    PytestRunner.execute_pytest = timed_clean


def install(path: Path, *, mutant_names: Iterable[str]) -> None:
    if version("mutmut") != MUTMUT:
        reason = f"External coverage requires mutmut {MUTMUT}"
        raise ValueError(reason)
    coverage = CoverageRun(path.resolve(), mutant_names=mutant_names)
    __main__.collect_or_load_stats = coverage.load
    __main__.collect_source_file_mutation_data = coverage.verify_mutants
    __main__.run_forced_fail_test = coverage.verify_runner
    configure_pytest(coverage)
    configure_collection(coverage)
