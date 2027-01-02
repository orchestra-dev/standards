from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base import ast_grep
from checks.base.exceptions import RULES
from checks.base.schema import EMPTY_MAPPING
from checks.runtime import schemas
from standards_testkit.helpers import entry, load, ok
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome
lazy from std.collections import OrderedMapping

from standards_python.languages.python import DECODERS, STANDARD_MODULES
from standards_python.rules import banned
from standards_python.rules.catalog import BOOL_FIELD
from standards_python.rules.items import sources_items

FIRST: Final = PurePosixPath("src/a.py")
SECOND: Final = PurePosixPath("src/b.py")
SENTINEL: Final = "defensive-none-return-heavy"
GUARD: Final = "isinstance-guard-raise"
MESSAGE: Final = "swallows every error and returns a sentinel"


def fields[Metadata](
    path: PurePosixPath,
    line: int,
    rule: str = SENTINEL,
    metadata: OrderedMapping[str, Metadata] | None = None,
    severity: str = "warning",
) -> OrderedMapping[str, object]:
    return FrozenOrderedDict.of({
        "file": path.as_posix(),
        "range": FrozenOrderedDict.of({
            "start": FrozenOrderedDict.of({"line": line, "column": 4}),
            "end": FrozenOrderedDict.of({"line": line, "column": 9}),
        }),
        "ruleId": rule,
        "severity": severity,
        "message": MESSAGE,
        "metadata": metadata
        if metadata is not None
        else FrozenOrderedDict.of({"min_file_count": 2}),
    })


def finding[Metadata](
    path: PurePosixPath,
    line: int,
    rule: str = SENTINEL,
    metadata: OrderedMapping[str, Metadata] | None = None,
    severity: str = "warning",
) -> str:
    return dumps(fields(path, line, rule, metadata, severity), default=dict)


def banned_run(
    report: str,
    files: Iterable[PurePosixPath],
    exceptions: Exceptions,
    source: str = "",
) -> Outcome:
    sources = FrozenOrderedDict.of_pairs((path, source) for path in files)
    records = schemas.known(DECODERS, wanted=ast_grep.wanted(report))
    items = FrozenList.of(sources_items(sources))
    named = ast_grep.located(
        report,
        items=items,
        records=records,
    )
    return banned.run(
        ok(named),
        sources=sources,
        exceptions=exceptions,
        standard=STANDARD_MODULES,
    )


def scanned(*findings: str, exceptions: str | None = None) -> Outcome:
    return banned_run("".join(f"{f}\n" for f in findings), (), load(exceptions))


@pytest.mark.parametrize(
    ("source", "replacement"),
    FrozenList(
        ("from collections.abc import Sequence", "OrderedSequence"),
        ("from collections.abc import Mapping as Map", "OrderedMapping"),
        ("from collections.abc import Set as AbstractSet", "OrderedSet"),
        ("from collections.abc import AbstractSet", "OrderedSet"),
        ("from collections.abc import Container", "__contains__"),
        ("from collections.abc import Hashable", "__hash__"),
        ("from collections.abc import Awaitable", "define a protocol"),
        ("from collections import OrderedDict", "FrozenOrderedDict"),
        ("from collections import ChainMap", "a | b"),
        ("from collections import namedtuple", "@record"),
        ("from collections import Counter", "items ^ tallied()"),
        ("lazy from collections import defaultdict", "items ^ grouped(by=key)"),
        ("from collections import deque", "FrozenList"),
        ("from collections.abc import *", "Iterable"),
        ("lazy import collections.abc as abc", "Iterable"),
        ("import os, collections as col", "std.collections"),
        ("from collections import abc", "Iterable"),
    ),
)
def test_collections_imports_name_their_replacements(
    source: str,
    replacement: str,
) -> None:
    outcome = banned_run("", (FIRST,), load(None), source)
    issue, summary = outcome.lines
    assert "no-collections-module" in issue
    assert replacement in issue
    assert summary == "Found 1 issues"


def test_each_restricted_name_in_a_grouped_import_gets_its_own_finding() -> (
    None
):
    outcome = banned_run(
        "",
        (FIRST,),
        load(None),
        "lazy from collections.abc import (\n    Iterator,\n    Mapping,\n    Set,\n)",
    )
    mapping, ordered_set, summary = outcome.lines
    assert mapping.startswith("src/a.py:3:5: no-collections-module")
    assert "OrderedMapping" in mapping
    assert ordered_set.startswith("src/a.py:4:5: no-collections-module")
    assert "OrderedSet" in ordered_set
    assert summary == "Found 2 issues"


def test_collections_protocols_and_unrelated_modules_pass() -> None:
    outcome = banned_run(
        "",
        (FIRST,),
        load(None),
        (
            "from collections.abc import Callable, Generator, Iterable, Iterator\n"
            "from .collections import Counter\n"
            "from collectionsx import Mapping\n"
            "from std.collections import OrderedMapping\n"
        ),
    )
    assert outcome.status == 0


def test_a_rule_below_its_file_count_passes() -> None:
    outcome = scanned(finding(FIRST, 2))
    assert outcome.lines == ("All checks passed",)
    assert outcome.status == 0


def test_a_rule_at_its_file_count_reports_each_finding() -> None:
    outcome = scanned(
        finding(FIRST, 2),
        finding(FIRST, 9),
    )
    assert outcome.lines == (
        f"src/a.py:3:5: {SENTINEL} {MESSAGE}",
        f"src/a.py:10:5: {SENTINEL} {MESSAGE}",
        "Found 2 issues",
    )
    assert outcome.status == 1


def test_the_file_count_is_per_file_and_per_rule() -> None:
    outcome = scanned(
        finding(FIRST, 2),
        finding(SECOND, 2),
        finding(SECOND, 5, "return-none-guard-ladder"),
    )
    assert outcome.lines == ("All checks passed",)


def test_a_rule_fails_its_check_whatever_its_severity() -> None:
    outcome = scanned(
        finding(FIRST, 2, GUARD, severity="info"),
        finding(FIRST, 9, GUARD, severity="info"),
    )
    assert outcome.lines == (
        f"src/a.py:3:5: {GUARD} {MESSAGE}",
        f"src/a.py:10:5: {GUARD} {MESSAGE}",
        "Found 2 issues",
    )
    assert outcome.status == 1


def test_a_rule_without_a_file_count_reports_its_first_finding() -> None:
    outcome = scanned(finding(FIRST, 0, "for-range-len", EMPTY_MAPPING))
    assert outcome.lines == (
        f"src/a.py:1:5: for-range-len {MESSAGE}",
        "Found 1 issues",
    )


def test_a_rule_with_metadata_but_no_file_count_reports_its_first_finding() -> (
    None
):
    category = FrozenOrderedDict.of({"category": "banned"})
    outcome = scanned(
        finding(
            FIRST,
            0,
            "for-range-len",
            category,
        ),
    )
    assert outcome.lines == (
        f"src/a.py:1:5: for-range-len {MESSAGE}",
        "Found 1 issues",
    )


def test_an_exception_drops_the_findings_of_its_rule_in_its_paths() -> None:
    outcome = scanned(
        finding(FIRST, 2),
        finding(FIRST, 9),
        exceptions=entry("src/*.py", rule=f"{SENTINEL}"),
    )
    assert outcome.lines == ("All checks passed",)


def test_an_exception_of_another_rule_drops_nothing() -> None:
    outcome = scanned(
        finding(FIRST, 2),
        finding(FIRST, 9),
        exceptions=entry("src/*.py", rule="for-range-len"),
    )
    *_, summary = outcome.lines
    assert summary == "Found 2 issues"


def test_a_rule_exception_needs_a_finding_at_the_file_threshold() -> None:
    path = FIRST
    rule = f"{SENTINEL}"
    exceptions = load(
        entry("src/*.py", rule=rule) + entry(path.as_posix(), rule=rule)
    )
    one = f"{finding(path, 2)}\n"
    live = banned_run(f"{one}{finding(path, 9)}\n", (path,), exceptions)
    assert live.status == 0
    stale = banned_run(one, (path,), exceptions)
    assert stale.status == 1
    assert FrozenList.of(
        label
        for label, _, _ in (line.partition(": ") for line in stale.lines[:-1])
    ) == (
        f"exceptions.toml (src/*.py, {rule})",
        f"exceptions.toml ({path}, {rule})",
    )
    assert FrozenList.of(found.rule for found in stale.findings) == (
        RULES,
        RULES,
    )
    assert banned_run("", (PurePosixPath("other.py"),), exceptions).status == 0


STORE: Final = (
    "class Store:\n"
    "    def load(self):\n"
    "        a = 1\n"
    "        b = 2\n"
    "        c = 3\n"
    "    def save(self):\n"
    "        d = 4\n"
    "        e = 5\n"
    "        f = 6\n"
    "        g = 7\n"
)


def test_a_named_exception_excuses_only_the_python_items_it_names() -> None:
    excepted = entry("src/a.py", rule=GUARD) + 'names = ["Store.load"]\n'
    report = "".join(
        f"{finding(PurePosixPath('src/a.py'), line, GUARD)}\n"
        for line in (2, 3, 6)
    )
    outcome = banned_run(report, (FIRST,), load(excepted), STORE)
    assert outcome.lines == (
        f"src/a.py:7:5: {GUARD} {MESSAGE}",
        "Found 1 issues",
    )


def test_a_named_python_item_without_a_finding_is_stale() -> None:
    excepted = (
        entry("src/a.py", rule=GUARD) + 'names = ["Store.load", "Store.drop"]\n'
    )
    report = "".join(
        f"{finding(PurePosixPath('src/a.py'), line, GUARD)}\n"
        for line in (2, 3)
    )
    outcome = banned_run(report, (FIRST,), load(excepted), STORE)
    assert outcome.lines == (
        (
            f"exceptions.toml (src/a.py, {GUARD}): names `Store.drop`, which"
            " matches no finding; fix: remove the name"
        ),
        "Found 1 issues",
    )


def test_an_exception_for_a_boolean_rule_is_left_to_the_boolean_check() -> None:
    excepted = entry("src/a.py", rule=BOOL_FIELD)
    outcome = banned_run("", (FIRST,), load(excepted), STORE)
    assert outcome.status == 0
