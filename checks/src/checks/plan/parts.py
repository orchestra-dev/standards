import re
from dataclasses import field
from itertools import chain
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterator

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Err, Result
from std.schema import Malformed
lazy from std.collections import OrderedSequence

from checks.base.values import Outcome, summarized
from checks.plan.command_checks import (
    CHECKS_TOML,
    NAME,
    STRINGS,
    texts,
    unknown_keys,
    unknown_problem,
)
from checks.rules.repository import part_coverage
from checks.rules.repository.markdown import Specs
from checks.rules.repository.part_coverage import Covering
lazy from checks.base.collections import (
    Membership,
    ReadableMapping,
    ReadableSequence,
)
lazy from checks.base.exceptions import Exceptions
lazy from checks.plan.selection import Mode

TEST_ENV: Final = "test-env"
TEST_FILES: Final = "test-files"
TEST_TREES: Final = "test-trees"
ENV_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
PART_KEYS: Final = FrozenOrderedSet[str]((
    "language",
    "path",
    "checks",
    TEST_ENV,
    TEST_FILES,
    TEST_TREES,
))
SPECS: Final = "specs"
UNFIT_SPECS: Final = (
    f"{CHECKS_TOML}: `{SPECS}` names no folder below the root; fix: set it to"
    " the specs folder by its path from the repository root, such as"
    ' `specs = "docs"`'
)
PART_KEY_NAMES: Final = ", ".join(f"`{key}`" for key in PART_KEYS)


@final
@record
class Part:
    language: str
    path: PurePosixPath
    checks: FrozenList[str] = field(default_factory=FrozenList)
    test_env: FrozenList[str] = field(default_factory=FrozenList)
    test_file_variables: FrozenList[str] = field(default_factory=FrozenList)
    test_trees: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class Parts:
    entries: FrozenList[Part]
    problems: FrozenList[str]


@final
@record
class PartTable:
    language: str | None = None
    path: PurePosixPath | None = None
    checks: FrozenList[str] | None = field(default_factory=FrozenList)
    test_env: FrozenList[str] | None = field(default_factory=FrozenList)
    test_file_variables: FrozenList[str] | None = field(
        default_factory=FrozenList
    )
    test_trees: FrozenList[str] | None = field(default_factory=FrozenList)
    unknown: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class UnfitSpecs: ...


@final
@record
class PartsFile:
    parts: FrozenList[PartTable | None] = field(default_factory=FrozenList)
    specs: Specs | UnfitSpecs | None = None


def path_problems(where: str, *, path: PurePosixPath | None) -> Iterator[str]:
    if path is None:
        yield (
            f"{where} has no relative folder in `path`; fix: set `path` to the"
            ' folder of the part from the root, such as `path = "checks"`,'
            ' or `"."` for the root'
        )


def language_problems(
    where: str,
    *,
    language: str | None,
    languages: ReadableSequence[str],
) -> Iterator[str]:
    if language in languages:
        return
    names = " or ".join(f"`{name}`" for name in languages)
    yield f"{where} has no known language; fix: set `language` to {names}"


def names(value: OrderedSequence[str] | None) -> bool:
    found = texts(value)
    return found is not None and all(NAME.fullmatch(name) for name in found)


def list_problems(where: str, *, fields: PartTable) -> Iterator[str]:
    if not names(fields.checks):
        yield (
            f"{where} checks {STRINGS} of lowercase letters, digits and -,"
            ' such as `checks = ["doc-links"]`'
        )

    for key, value in (
        (TEST_ENV, fields.test_env),
        (TEST_FILES, fields.test_file_variables),
        (TEST_TREES, fields.test_trees),
    ):
        found = texts(value)
        if found is None or any(not ENV_NAME.fullmatch(name) for name in found):
            yield (
                f"{where} `{key}` {STRINGS} of environment variable names,"
                f' such as `{key} = ["FIXTURE"]`'
            )


def part_problems(
    where: str,
    *,
    fields: PartTable,
    languages: ReadableSequence[str],
) -> Iterator[str]:
    if unknown := unknown_keys(fields.unknown, known=PART_KEYS):
        yield unknown_problem(where, unknown=unknown, known=PART_KEY_NAMES)
        return
    yield from language_problems(
        where,
        language=fields.language,
        languages=languages,
    )
    yield from path_problems(where, path=fields.path)
    yield from list_problems(where, fields=fields)


def parse_part(fields: PartTable) -> Part:
    return Part(
        language=str(fields.language),
        path=fields.path or PurePosixPath(),
        checks=texts(fields.checks) or FrozenList(),
        test_env=texts(fields.test_env) or FrozenList(),
        test_file_variables=texts(fields.test_file_variables) or FrozenList(),
        test_trees=texts(fields.test_trees) or FrozenList(),
    )


def entry_problems(
    index: int,
    *,
    fields: PartTable,
    earlier: Membership[PurePosixPath | None | None],
    languages: ReadableSequence[str],
) -> FrozenList[str]:
    where = f"{CHECKS_TOML}: part {index + 1}"
    repeat = (
        f"{where} repeats the path `{fields.path}`; fix:"
        " declare each folder once"
    )
    return FrozenList((
        *part_problems(where, fields=fields, languages=languages),
        *((repeat,) if fields.path in earlier else ()),
    ))


def load(
    document: Result[PartsFile, Malformed] | None,
    *,
    languages: ReadableSequence[str],
) -> Parts:
    if isinstance(document, Err):
        problem = f"{CHECKS_TOML}: {document.error.message}; fix: correct the TOML there"
        return Parts(entries=FrozenList(), problems=FrozenList((problem,)))
    data = document.value if document is not None else PartsFile()
    entries = FrozenList(entry or PartTable() for entry in data.parts)
    paths = FrozenList(fields.path for fields in entries)
    checked = FrozenList(
        (
            fields,
            entry_problems(
                index,
                fields=fields,
                earlier=paths[:index],
                languages=languages,
            ),
        )
        for index, fields in enumerate(entries)
    )
    unfit = isinstance(data.specs, UnfitSpecs)
    return Parts(
        entries=FrozenList(
            parse_part(fields) for fields, found in checked if not found
        ),
        problems=FrozenList((
            *chain.from_iterable(found for _, found in checked),
            *((UNFIT_SPECS,) if unfit else ()),
        )),
    )


def coverage(
    loaded: Parts,
    *,
    paths: ReadableMapping[str, str],
    exceptions: Exceptions,
) -> Outcome:
    if loaded.problems:
        return summarized(loaded.problems)
    if not loaded.entries:
        return summarized(FrozenList(), passing="No parts declared")
    return part_coverage.checked(
        paths,
        parts=FrozenList(
            Covering(language=part.language, path=part.path)
            for part in loaded.entries
            if not part.checks
        ),
        exceptions=exceptions,
    )


RERUN: Final = (
    "checks verify: a check has no pass; fix: run `checks run` on this tree"
    " and push"
)


def failures(
    mode: Mode, *, statuses: ReadableMapping[str, int]
) -> FrozenList[str]:
    failed = FrozenList(path for path, status in statuses.items() if status)
    if not failed:
        return FrozenList()
    told = f"checks {mode}: failed in {', '.join(failed)}"
    return FrozenList((told, *((RERUN,) if mode == "verify" else ())))
