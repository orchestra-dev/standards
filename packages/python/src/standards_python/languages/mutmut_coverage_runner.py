import os
from collections import defaultdict
from importlib.metadata import version
from json import JSONDecodeError, dumps, loads
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import process_time
from typing import Final, TypedDict, cast, final
lazy from collections.abc import Iterable, Mapping, Sequence

lazy import pytest
lazy from mutmut import __main__
lazy from mutmut.__main__ import CatchOutput
lazy from mutmut.configuration import config
lazy from mutmut.mutation.data import SourceFileMutationData
lazy from mutmut.mutation.file_mutation import FailedTypeCheckMutant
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
BAD_VERSION: Final = "Unknown external mutmut coverage version"
BAD_ASSOCIATIONS: Final = "No discovered function key matches generated mutants"
MISSING_CACHE: Final = "Dynamic coverage was not stored"
BAD_SELECTION: Final = (
    "External mutmut coverage must name every selected mutant"
)
BAD_GENERATION: Final = (
    "Generated mutants differ from the external coverage selection"
)

type TestPriority = tuple[str, int]
type Mutants = tuple[
    list[tuple[SourceFileMutationData, str, int | None]],
    dict[str, SourceFileMutationData],
]


class Coverage(TypedDict, closed=True):
    version: int
    tests: Mapping[str, Sequence[TestPriority]]
    native_cache: str | None
    recorded: RecordedManifest | None
    discover: bool


class RecordedManifest(TypedDict, closed=True):
    collected: Sequence[str]
    profile: str | None


class DynamicCoverage(TypedDict, closed=True):
    version: int
    tests: Mapping[str, Iterable[str]]
    seconds: Mapping[str, float]


class PytestOptions(TypedDict, total=False, closed=True):
    plugins: Sequence[object]


def selector(nodeid: str) -> str:
    path, separator, test = nodeid.partition("::")
    name, _, _ = test.partition("[")
    return path + separator + name


def ranked(node: str, *, ranking: Mapping[str, int]) -> tuple[int, str]:
    path, _, _ = node.partition("::")
    return ranking.get(
        node, ranking.get(selector(node), ranking.get(path, 2))
    ), node


def ordered_tests(
    tests: Iterable[str], *, ranking: Mapping[str, int]
) -> Sequence[str]:
    return sorted(tests, key=lambda node: ranked(node, ranking=ranking))


def compatible_pytest_args(arguments: Sequence[str]) -> bool:
    match arguments:
        case []:
            return True
        case ["-p", "mutmut_killers", *rest]:
            return compatible_pytest_args(rest)
        case ["--hypothesis-profile", profile, *rest] if not profile.startswith(
            "-"
        ):
            return compatible_pytest_args(rest)
        case [option, *rest] if option.startswith("--hypothesis-profile="):
            return compatible_pytest_args(rest)
        case _:
            return False


def read_coverage(path: Path, *, mutant_names: Sequence[str]) -> Coverage:
    data = cast("Coverage", loads(path.read_text(encoding="utf-8")))
    if data.get("version") == VERSION and sorted(data.get("tests")) == sorted(
        mutant_names
    ):
        return data
    reason = BAD_VERSION if data.get("version") != VERSION else BAD_SELECTION
    raise ValueError(reason)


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


def load_recorded(priorities: Mapping[str, Mapping[str, int]]) -> None:
    by_function = state().tests_by_mangled_function_name
    for mutant, tests in priorities.items():
        function = mangled_name_from_mutant_name(mutant)
        selected = set(tests)
        if by_function.setdefault(function, selected) != selected:
            reason = f"Conflicting test selections for {function}"
            raise ValueError(reason)


def read_dynamic(path: Path | None) -> DynamicCoverage | None:
    if path is None or not path.is_file():
        return None
    try:
        raw = cast(
            "DynamicCoverage | None", loads(path.read_text(encoding="utf-8"))
        )
    except FileNotFoundError, JSONDecodeError:
        return None
    match raw:
        case {
            "version": int() as found,
            "tests": dict(),
            "seconds": dict(),
        } if found == VERSION:
            return raw
        case _:
            return None


def store_dynamic(path: Path) -> None:
    current = state()
    data = DynamicCoverage(
        version=VERSION,
        tests=current.tests_by_mangled_function_name,
        seconds=current.duration_by_test,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as staging:
        _ = staging.write(dumps(data, default=sorted))
    _ = Path(staging.name).replace(path)


@final
class Timings:
    def __init__(self) -> None:
        self.seconds = defaultdict[str, float](float)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.seconds.update((
            (
                report.nodeid,
                self.seconds.get(report.nodeid, 0.0) + report.duration,
            ),
        ))

    def write(self, path: Path) -> None:
        _ = path.write_text(dumps(self.seconds), encoding="utf-8")


@final
class CoverageRun:
    def __init__(self, path: Path, *, mutant_names: Sequence[str]) -> None:
        data = read_coverage(path, mutant_names=mutant_names)
        self.priorities = {
            name: dict(tests) for name, tests in data.get("tests").items()
        }
        self.recorded = data.get("recorded")
        self.discover = data.get("discover", False)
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

    @property
    def tests(self) -> Sequence[str]:
        by_function = state().tests_by_mangled_function_name
        return sorted({
            test
            for name in self.priorities
            for test in by_function.get(mangled_name_from_mutant_name(name), ())
        })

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
        profile = cast(
            "str | None", loads(self.witness_path.read_text(encoding="utf-8"))
        )
        return profile == recorded.get("profile")

    def load(
        self,
        runner: MutantRunner,
        *,
        mutants_caught_by_type_checker: Mapping[str, FailedTypeCheckMutant]
        | None = None,
        apply_config_invalidation: bool = False,
        invalidate_stale_callers: bool = True,
    ) -> None:
        _ = (
            mutants_caught_by_type_checker,
            apply_config_invalidation,
            invalidate_stale_callers,
        )
        if cached := read_dynamic(self.cache):
            state().tests_by_mangled_function_name.update(
                (name, set(tests))
                for name, tests in cached.get("tests").items()
            )
            state().duration_by_test.update(cached.get("seconds"))
            state().stats_time = 0.0
        elif self.confirmed_recording(runner):
            self.from_recording = True
            load_recorded(self.priorities)
            state().stats_time = 0.0
        else:
            self.discover_native(runner)

    def discover_native(self, runner: MutantRunner) -> None:
        if self.discover:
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

    def verify_mutants(self, *, mutant_names: Sequence[str]) -> Mutants:
        mutants, metadata = self.collect(mutant_names=sorted(mutant_names))
        if not self.discover and sorted(
            name for _, name, _ in mutants
        ) != sorted(self.priorities):
            raise ValueError(BAD_GENERATION)
        by_function = state().tests_by_mangled_function_name
        if self.discovered:
            self.store_discovered(metadata)
        if self.discover:
            raise SystemExit(
                int(self.cache is None or not self.cache.is_file())
            )
        for name in mutant_names:
            _ = by_function.setdefault(
                mangled_name_from_mutant_name(name), set()
            )
        return mutants, metadata

    def store_discovered(
        self, metadata: Mapping[str, SourceFileMutationData]
    ) -> None:
        by_function = state().tests_by_mangled_function_name
        if by_function and not any(
            mangled_name_from_mutant_name(name) in by_function
            for data in metadata.values()
            for name in data.exit_code_by_key
        ):
            raise ValueError(BAD_ASSOCIATIONS)
        if self.cache is not None:
            store_dynamic(self.cache)

    def verify_runner(self, runner: MutantRunner) -> None:
        if tests := self.tests:
            if self.from_recording:
                timings = cast(
                    "dict[str, float]",
                    loads(self.timing_path.read_text(encoding="utf-8")),
                )
                state().duration_by_test.update(
                    (test, timings.get(test, 0.0)) for test in tests
                )
            self.forced_fail(runner)
        if not self.from_recording:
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
        self: PytestRunner, *, mutant_name: str | None, tests: Iterable[str]
    ) -> int:
        ranking = coverage.priorities.get(mutant_name or "")
        selected = (
            sorted(tests)
            if ranking is None
            else ordered_tests(tests, ranking=ranking)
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
        self: PytestRunner, params: list[str], **kwargs: object
    ) -> int:
        phase = os.environ.get(MUTANT)
        options: PytestOptions = cast("PytestOptions", kwargs)
        plugins = options.get("plugins", ())
        if phase == "list_all_tests":
            return execute(
                self,
                params,
                plugins=(*plugins, ProfileWitness(coverage.witness_path)),
            )
        if not coverage.from_recording or phase or "--collect-only" in params:
            return execute(self, params, **kwargs)
        timings = Timings()
        status = execute(self, params, plugins=(*plugins, timings))
        if status == 0:
            timings.write(coverage.timing_path)
        return status

    PytestRunner.execute_pytest = timed_clean


def install(path: Path, *, mutant_names: Sequence[str]) -> None:
    if version("mutmut") != MUTMUT:
        reason = f"External coverage requires mutmut {MUTMUT}"
        raise ValueError(reason)
    coverage = CoverageRun(path.resolve(), mutant_names=mutant_names)
    __main__.collect_or_load_stats = coverage.load
    __main__.collect_source_file_mutation_data = coverage.verify_mutants
    __main__.run_forced_fail_test = coverage.verify_runner
    configure_pytest(coverage)
    configure_collection(coverage)
