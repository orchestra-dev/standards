from itertools import chain
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterator

from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.record import amend, record, to
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedSequence

from checks.plan.command_checks import (
    CHECKS_TOML,
    ChecksFile,
    EndToEndTable,
    unknown_keys,
    unknown_problem,
)
from checks.plan.units import at_root
lazy from checks.base.ast_grep import Match

SUITE_CONFIG: Final = at_root(CHECKS_TOML.as_posix(), "e2e")
E2E_RUNS: Final = 8
STARTS_OWN_PROGRAM: Final = "starts-own-program"
E2E_KEYS: Final = FrozenOrderedSet[str]("path")


@final
@record
class EndToEndSuite:
    path: PurePosixPath


@final
@record
class EndToEnd:
    suites: FrozenList[EndToEndSuite]
    problems: FrozenList[str]


def suite_problems(
    where: str,
    *,
    fields: EndToEndTable,
    files: OrderedSet[str],
) -> Iterator[str]:
    if unknown := unknown_keys(fields.unknown, known=E2E_KEYS):
        yield unknown_problem(where, unknown=unknown, known="`path`")
        return
    path = fields.path
    if path is None or str(path) not in files:
        yield (
            f"{where} names no test file of the project in `path`; fix: set"
            " `path` to one test file from the root, such as"
            ' `path = "tests/test_cli.py"`, or remove the table'
        )


def load(
    document: Result[ChecksFile, Malformed] | None,
    *,
    files: OrderedSet[str],
) -> EndToEnd:
    match document:
        case Err():
            problem = f"{CHECKS_TOML}: {document.error.message}; fix: correct the TOML there"
            return EndToEnd(suites=FrozenList(), problems=FrozenList(problem))
        case Ok(data):
            pass
        case None:
            data = ChecksFile()
    entries = FrozenList.of(entry or EndToEndTable() for entry in data.e2e)
    checked = FrozenList.of(
        (
            fields,
            FrozenList.of(
                suite_problems(
                    f"{CHECKS_TOML}: e2e {index + 1}",
                    fields=fields,
                    files=files,
                ),
            ),
        )
        for index, fields in enumerate(entries)
    )
    return EndToEnd(
        suites=FrozenList.of(
            EndToEndSuite(path=fields.path)
            for fields, found in checked
            if not found and fields.path is not None
        ),
        problems=FrozenList.of(
            chain.from_iterable(found for _, found in checked)
        ),
    )


def within(loaded: EndToEnd, *, prefix: str) -> Iterator[EndToEndSuite]:
    return (
        EndToEndSuite(path=suite.path.relative_to(prefix))
        for suite in loaded.suites
        if suite.path.is_relative_to(prefix)
    )


def over_cap(run: Match, *, runs: int) -> Match:
    return amend(
        run,
        to(
            Match,
            message=(
                f"this end-to-end suite starts the whole program {runs} times,"
                f" past the cap of {E2E_RUNS} for an `[[e2e]]` suite; fix: test"
                " the rules in process, through their functions or the case"
                f" runner, and keep at most {E2E_RUNS} runs that test the wiring"
            ),
        ),
    )


def started(
    found: OrderedSequence[Match],
    *,
    suites: OrderedSequence[EndToEndSuite],
) -> FrozenList[Match]:
    declared = FrozenOrderedSet.of(suite.path for suite in suites)
    runs = FrozenList.of(
        match
        for match in found
        if match.rule == STARTS_OWN_PROGRAM and match.path in declared
    )
    by_path = FrozenList.of(
        FrozenList.of(run for run in runs if run.path == path)
        for path in FrozenOrderedSet.of(run.path for run in runs)
    )
    return FrozenList(
        *(match for match in found if match not in runs),
        *(
            over_cap(run, runs=len(suite))
            for suite in by_path
            for index, run in enumerate(suite)
            if index == E2E_RUNS
        ),
    )
