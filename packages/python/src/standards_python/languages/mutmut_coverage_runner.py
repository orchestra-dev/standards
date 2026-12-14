import json
import os
from collections import defaultdict
from importlib.metadata import version
from typing import Final, TypedDict, cast, final
lazy from collections.abc import Iterable, Mapping, Sequence
lazy from pathlib import Path

lazy import pytest
lazy from mutmut import __main__ as main
lazy from mutmut.mutation.data import SourceFileMutationData
lazy from mutmut.runners.harness import PytestRunner
lazy from mutmut.state import state
lazy from mutmut.stats import save_stats
lazy from mutmut.utils.format_utils import mangled_name_from_mutant_name
lazy from mutmut.workers.isolation import MutantRunner

VERSION: Final = 1
MUTMUT: Final = "3.10.0"
MUTANT: Final = "MUTANT_UNDER_TEST"
BAD_VERSION: Final = "Unknown external mutmut coverage version"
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
    tests: dict[str, list[TestPriority]]


@final
class ExternalCoverageError(ValueError):
    pass


def selector(nodeid: str) -> str:
    path, separator, test = nodeid.partition("::")
    return path + separator + test.partition("[")[0]


def ordered_tests(
    tests: Iterable[str], *, ranking: Mapping[str, int]
) -> list[str]:
    return sorted(tests, key=lambda test: (ranking.get(test, 0), test))


def read_coverage(path: Path, *, mutant_names: Sequence[str]) -> Coverage:
    data = cast("Coverage", json.loads(path.read_text(encoding="utf-8")))
    if data["version"] != VERSION:
        raise ExternalCoverageError(BAD_VERSION)
    if set(data["tests"]) != set(mutant_names):
        raise ExternalCoverageError(BAD_SELECTION)
    return data


def function_tests(
    priorities: Mapping[str, Mapping[str, int]],
) -> dict[str, set[str]]:
    by_function: dict[str, set[str]] = {}
    for mutant, tests in priorities.items():
        function = mangled_name_from_mutant_name(mutant)
        selected = set(tests)
        if by_function.setdefault(function, selected) != selected:
            reason = f"Conflicting test selections for {function}"
            raise ExternalCoverageError(reason)
    return by_function


@final
class Timings:
    def __init__(self) -> None:
        self.seconds: defaultdict[str, float] = defaultdict(float)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.seconds[selector(report.nodeid)] += report.duration
        self.seconds[report.nodeid.partition("::")[0]] += report.duration


@final
class CoverageRun:
    def __init__(self, path: Path, *, mutant_names: Sequence[str]) -> None:
        data = read_coverage(path, mutant_names=mutant_names)
        self.priorities = {
            name: dict(tests) for name, tests in data["tests"].items()
        }
        self.by_function = function_tests(self.priorities)
        self.tests = sorted({
            test for tests in self.by_function.values() for test in tests
        })
        self.timing_path = path.with_suffix(".timings.json")
        self.timing_path.unlink(missing_ok=True)
        self.collect = main.collect_source_file_mutation_data
        self.forced_fail = main.run_forced_fail_test

    def load(self, *args: object, **kwargs: object) -> None:
        _ = args, kwargs
        state().tests_by_mangled_function_name.update(self.by_function)
        state().stats_time = 0.0

    def verify_mutants(
        self, *, mutant_names: tuple[str, ...] | list[str]
    ) -> Mutants:
        mutants, metadata = self.collect(mutant_names=mutant_names)
        if {name for _, name, _ in mutants} != set(self.priorities):
            raise ExternalCoverageError(BAD_GENERATION)
        return mutants, metadata

    def verify_runner(self, runner: MutantRunner) -> None:
        if self.tests:
            timings = cast(
                "dict[str, float]",
                json.loads(self.timing_path.read_text(encoding="utf-8")),
            )
            state().duration_by_test.update(
                (test, timings.get(test, 0.0)) for test in self.tests
            )
            self.forced_fail(runner)
        save_stats()


def configure_pytest(coverage: CoverageRun) -> None:
    run = PytestRunner.run_tests
    clean = PytestRunner.run_clean_tests
    execute = PytestRunner.execute_pytest

    def prioritized(
        self: PytestRunner, *, mutant_name: str | None, tests: Iterable[str]
    ) -> int:
        ranking = coverage.priorities.get(mutant_name or "", {})
        ordered = ordered_tests(tests, ranking=ranking)
        return run(self, mutant_name=mutant_name, tests=ordered)

    def timed_clean(
        self: PytestRunner, params: list[str], **kwargs: object
    ) -> int:
        if os.environ.get(MUTANT) or "--collect-only" in params:
            return execute(self, params, **kwargs)
        timings = Timings()
        status = execute(self, params, plugins=(timings,), **kwargs)
        if status == 0:
            _ = coverage.timing_path.write_text(
                json.dumps(timings.seconds), encoding="utf-8"
            )
        return status

    def clean_candidates(self: PytestRunner, *, tests: Iterable[str]) -> int:
        return clean(self, tests=tests) if coverage.tests else 0

    def fail_candidates(self: PytestRunner) -> int:
        return self.run_tests(mutant_name=None, tests=coverage.tests)

    PytestRunner.run_tests = prioritized
    PytestRunner.execute_pytest = timed_clean
    PytestRunner.run_clean_tests = clean_candidates
    PytestRunner.run_forced_fail = fail_candidates


def install(path: Path, *, mutant_names: Sequence[str]) -> None:
    if version("mutmut") != MUTMUT:
        reason = f"External coverage requires mutmut {MUTMUT}"
        raise ExternalCoverageError(reason)
    coverage = CoverageRun(path.resolve(), mutant_names=mutant_names)
    main.collect_or_load_stats = coverage.load
    main.collect_source_file_mutation_data = coverage.verify_mutants
    main.run_forced_fail_test = coverage.verify_runner
    configure_pytest(coverage)
