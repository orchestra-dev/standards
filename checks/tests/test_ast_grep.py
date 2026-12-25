from dataclasses import replace
from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from standards_testkit.helpers import entry, load, ok, posix_paths
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.result import Err, Result
from std.schema import Malformed

from checks.base import ast_grep
from checks.base.items import UNNAMED
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Finding, Outcome
from checks.runtime.schemas import DECODERS, known

RULE: Final = "pub-field-private-struct"
MESSAGE: Final = "a `pub` field on a private struct reaches no further"
NO_FILES: Final = FrozenList[str]()


def fields(**changed: object) -> OrderedMapping[str, object]:
    return (
        FrozenOrderedDict.of({
            "file": "src/a.rs",
            "range": FrozenOrderedDict.of({
                "start": FrozenOrderedDict.of({"line": 2, "column": 4}),
                "end": FrozenOrderedDict.of({"line": 2, "column": 9}),
            }),
            "ruleId": RULE,
            "severity": "error",
            "note": None,
            "message": MESSAGE,
        })
        | changed
    )


def record(**changed: object) -> str:
    return dumps(fields(**changed), default=dict)


def without(key: str) -> str:
    return dumps(
        FrozenOrderedDict.of({
            name: value for name, value in fields().items() if name != key
        }),
        default=dict,
    )


def parsed_result(*lines: str) -> Result[FrozenList[ast_grep.Match], Malformed]:
    report = "".join(f"{line}\n" for line in lines)
    required = ast_grep.wanted(report)
    return ast_grep.parsed(
        report,
        records=known(DECODERS, wanted=required),
    )


def parsed(*lines: str) -> FrozenList[ast_grep.Match]:
    return ok(parsed_result(*lines))


def judged(
    *lines: str,
    files: Iterable[str] = NO_FILES,
    exceptions: str | None = None,
    items: Iterable[str] = (),
) -> FrozenList[Finding]:
    return ok(
        judged_result(*lines, files=files, exceptions=exceptions, items=items),
    ).findings


def judged_result(
    *lines: str,
    files: Iterable[str] = NO_FILES,
    exceptions: str | None = None,
    items: Iterable[str] = (),
) -> Result[Outcome, Malformed]:
    report = "".join(f"{line}\n" for line in lines)
    listed = "".join(f"{line}\n" for line in items)
    required = ast_grep.wanted(report, items=listed)
    return ast_grep.run(
        ast_grep.Scanned(
            report=report,
            files=posix_paths(files),
            rules=FrozenOrderedSet((RULE,)),
            items=listed,
        ),
        exceptions=load(exceptions),
        records=known(DECODERS, wanted=required),
    )


def spanned(
    start: tuple[int, int],
    end: tuple[int, int],
) -> OrderedMapping[str, object]:
    start_line, start_column = start
    end_line, end_column = end
    return FrozenOrderedDict.of({
        "start": FrozenOrderedDict.of({
            "line": start_line,
            "column": start_column,
        }),
        "end": FrozenOrderedDict.of({"line": end_line, "column": end_column}),
    })


def item(name: str, start: tuple[int, int], end: tuple[int, int]) -> str:
    return record(
        range=spanned(start, end),
        ruleId=ast_grep.ITEM,
        metaVariables=FrozenOrderedDict.of({
            "single": FrozenOrderedDict.of({
                "NAME": FrozenOrderedDict.of({"text": name}),
            }),
        }),
    )


def match_at(line: int, column: int = 14) -> str:
    return record(range=spanned((line, column), (line, column + 5)))


def test_a_scan_must_visit_each_nonempty_source_exactly_once() -> None:
    files = FrozenOrderedSet(posix_paths(("a.rs", "b.rs", "empty.rs")))
    empty = FrozenOrderedSet(posix_paths(("empty.rs",)))
    first = b"sg: entity|file|a.rs: language=Rust,appliedRuleCount=2\n"
    second = b"sg: entity|file|b.rs: language=Rust,appliedRuleCount=2\n"
    counts = b"sg: summary|file: scannedFileCount=3,skippedFileCount=1\n"
    rules = (
        b"sg: entity|rule|one: finalSeverity=Error\n"
        b"sg: entity|rule|two: finalSeverity=Error\n"
        b"sg: summary|rule: effectiveRuleCount=2,skippedRuleCount=1\n"
    )
    complete = second + first + counts + rules
    inventory = ast_grep.Inventory(
        files=files,
        empty=empty,
        shipped=FrozenOrderedSet(("one", "two", "item")),
        selected=ast_grep.WITHOUT_ITEMS,
    )
    assert inventory.accounted(complete)
    for bad in (
        b"",
        counts,
        first + counts + rules,
        first + first + counts + rules,
        complete + first,
        complete + counts,
        complete.replace(b"b.rs", b"c.rs"),
        complete.replace(b"b.rs: language=", b"b.rs: "),
        complete.replace(b"Rust,appliedRuleCount=2", b"Rust"),
        complete.replace(b"appliedRuleCount=2", b"appliedRuleCount=?"),
        complete.replace(b"finalSeverity=Error", b"finalSeverity=Off"),
        complete.replace(b"Count=1", b"Count=0"),
        complete.replace(b"|two:", b"|one:"),
        complete.replace(b"|two:", b"|three:"),
        complete.replace(b"effectiveRuleCount=2", b"effectiveRuleCount=0"),
        complete + rules,
        complete + b"ERROR: unreadable\n",
    ):
        assert not inventory.accounted(bad)


def test_item_scan_requires_only_the_item_rule() -> None:
    inventory = ast_grep.Inventory(
        files=FrozenOrderedSet(posix_paths(("a.rs",))),
        empty=FrozenOrderedSet(),
        shipped=FrozenOrderedSet(("one", "two", "item")),
        selected=ast_grep.ONLY_ITEMS,
    )
    trace = (
        b"sg: entity|rule|item: finalSeverity=Hint\n"
        b"sg: entity|file|a.rs: language=Rust,appliedRuleCount=1\n"
        b"sg: summary|file: scannedFileCount=1,skippedFileCount=0\n"
        b"sg: summary|rule: effectiveRuleCount=1,skippedRuleCount=2\n"
    )
    assert inventory.accounted(trace)
    assert inventory.accounted(
        trace.replace(b"appliedRuleCount=1", b"appliedRuleCount=0")
    )
    assert not replace(inventory, selected=FrozenList()).accounted(trace)
    assert not inventory.accounted(trace.replace(b"|item:", b"|one:"))
    assert not inventory.accounted(
        trace.replace(b"skippedRuleCount=2", b"skippedRuleCount=1")
    )


def test_ast_grep_keeps_positions_with_additional_offsets() -> None:
    report = record()
    offsets = report.replace('"line": 2', '"line": 2, "index": 82').replace(
        '"range": {', '"range": {"byteOffset": 4, '
    )
    assert parsed(offsets) == parsed(report)
    wrong = offsets.replace('"column": 4', '"column": "4"')
    problem = parsed_result(wrong)
    assert isinstance(problem, Err)
    assert "column" in problem.error.message


RUST_ITEMS: Final = (
    item("Shell", (0, 0), (9, 1)),
    item("ask", (1, 4), (4, 5)),
    item("tell", (5, 4), (8, 5)),
    item("top", (10, 0), (12, 1)),
    item("Config", (14, 0), (16, 1)),
    item("Deserialize", (14, 10), (14, 33)),
    item("Collector", (17, 0), (19, 1)),
    item("Visit", (17, 11), (17, 22)),
)


def test_a_match_prints_the_rules_note_as_its_fix() -> None:
    (match,) = parsed(record(note="drop the field's `pub`"))
    assert match.message == f"{MESSAGE}; fix: drop the field's `pub`"


@pytest.mark.parametrize(
    "variables",
    FrozenList((
        None,
        FrozenOrderedDict.of({
            "transformed": FrozenOrderedDict.of({"NAME": "field"})
        }),
        FrozenOrderedDict.of({
            "single": FrozenOrderedDict.of({
                "NAME": FrozenOrderedDict.of({"text": "field"}),
            }),
        }),
    )),
)
def test_unrelated_metavariables_keep_the_match(variables: object) -> None:
    note = "drop the field's `pub`"
    assert parsed(record(metaVariables=variables, note=note)) == parsed(
        record(note=note),
    )


def test_a_match_without_a_note_keeps_its_message() -> None:
    (match,) = parsed(without("note"))
    assert match.message == MESSAGE


def test_a_match_reads_its_place_rule_and_file_count() -> None:
    metadata = FrozenOrderedDict.of({"min_file_count": 2})
    found = parsed(
        record(
            file="src\\a.rs",
            metadata=metadata,
        ),
        without("metadata"),
    )
    assert found == (
        ast_grep.Match(
            path=PurePosixPath("src/a.rs"),
            line=3,
            column=4,
            rule=RULE,
            message=MESSAGE,
            item=UNNAMED,
            min_file_count=2,
        ),
        ast_grep.Match(
            path=PurePosixPath("src/a.rs"),
            line=3,
            column=4,
            rule=RULE,
            message=MESSAGE,
            item=UNNAMED,
            min_file_count=0,
        ),
    )


def at(
    path: PurePosixPath,
    line: int,
    column: int,
    rule: str = RULE,
) -> ast_grep.Match:
    return ast_grep.Match(
        path=path,
        line=line,
        column=column,
        rule=rule,
        message=MESSAGE,
        item=UNNAMED,
        min_file_count=2,
    )


def test_a_rule_reports_once_it_reaches_its_count_in_one_file() -> None:
    found = (
        at(PurePosixPath("b.rs"), 9, 0),
        at(PurePosixPath("a.rs"), 5, 2),
        at(PurePosixPath("b.rs"), 1, 0),
        at(PurePosixPath("a.rs"), 5, 1),
        at(PurePosixPath("c.rs"), 1, 0),
        at(PurePosixPath("d.rs"), 1, 0),
        at(PurePosixPath("d.rs"), 2, 0, "other"),
    )
    assert ast_grep.at_threshold(FrozenList(found)) == (
        at(PurePosixPath("a.rs"), 5, 1),
        at(PurePosixPath("a.rs"), 5, 2),
        at(PurePosixPath("b.rs"), 1, 0),
        at(PurePosixPath("b.rs"), 9, 0),
    )


def test_an_exception_outside_the_scanned_files_is_left_alone() -> None:
    excepted = entry("src/*.rs", rule=RULE) + entry("src/a.rs", rule="shell")
    assert not judged(files=FrozenList(("lib/a.rs",)), exceptions=excepted)
    (stale,) = judged(
        files=FrozenList(("lib/a.rs", "src/a.rs")),
        exceptions=excepted,
    )
    assert RULE in stale.message


def test_a_match_without_metadata_reports_at_its_first_finding() -> None:
    assert judged(record()) == (
        Finding(
            rule=RULE,
            message=MESSAGE,
            path=PurePosixPath("src/a.rs"),
            line=3,
        ),
    )


def test_an_exception_covers_a_match_by_its_rule_id() -> None:
    excepted = entry("src/*.rs", rule=RULE)
    assert not judged(
        record(),
        files=FrozenList(("src/a.rs",)),
        exceptions=excepted,
    )


def test_an_exception_without_a_match_is_stale() -> None:
    excepted = entry("src/*.rs", rule=RULE)
    (stale,) = judged(files=FrozenList(("src/a.rs",)), exceptions=excepted)
    assert stale.path == PurePosixPath("exceptions.toml")


def counted(count: int) -> str:
    return entry("src/*.rs", rule=RULE) + f"count = {count}\n"


def at_line(line: int) -> str:
    return record(
        range=FrozenOrderedDict.of({
            "start": FrozenOrderedDict.of({"line": line, "column": 0}),
            "end": FrozenOrderedDict.of({"line": line, "column": 1}),
        }),
    )


TWO_MATCHES: Final = (at_line(1), at_line(5))
IN_SRC: Final = FrozenList(("src/a.rs",))


def test_a_counted_exception_waives_exactly_its_count() -> None:
    assert not judged(*TWO_MATCHES, files=IN_SRC, exceptions=counted(2))


def test_a_counted_exception_fails_naming_the_excess() -> None:
    (stale,) = judged(*TWO_MATCHES, files=IN_SRC, exceptions=counted(1))
    assert stale.message == (
        f"(src/*.rs, {RULE}) has `count = 1`, but the rule finds 2 here, 1"
        " over; fix: change the code until it finds 1"
    )


def test_a_counted_exception_over_fewer_findings_names_the_count() -> None:
    (stale,) = judged(*TWO_MATCHES, files=IN_SRC, exceptions=counted(3))
    assert stale.message == (
        f"(src/*.rs, {RULE}) has `count = 3`, but the rule finds 2 here;"
        " fix: write `count = 2`"
    )


def test_a_counted_exception_without_a_match_is_stale() -> None:
    (stale,) = judged(files=IN_SRC, exceptions=counted(3))
    assert stale.message.endswith("matches no finding; fix: remove the entry")


@pytest.mark.parametrize(
    ("line", "field"),
    FrozenList((
        (without("ruleId"), "ruleId"),
        (without("file"), "file"),
        (without("message"), "message"),
        (without("range"), "range"),
        (record(range=EMPTY_MAPPING), "range"),
        (
            record(metadata=FrozenOrderedDict.of({"min_file_count": "2"})),
            "metadata",
        ),
        ("[1]", ""),
    )),
)
def test_a_malformed_record_reports_its_line_and_field(
    line: str,
    field: str,
) -> None:
    message = f"ast-grep line 2: Invalid JSON for AstGrepRecord: {field}"
    found = parsed_result(record(), line)
    assert isinstance(found, Err)
    assert found.error.message.startswith(message)


def test_invalid_json_reports_its_line() -> None:
    found = parsed_result(record(), "{")
    assert isinstance(found, Err)
    assert found.error.message.startswith(
        "ast-grep line 2: Invalid JSON for Value:"
    )


def test_each_rule_reads_its_case_and_the_files_its_config_shares() -> None:
    paths = (
        PurePosixPath("sgconfig.yml"),
        PurePosixPath("rules/top.yml"),
        PurePosixPath("tests/top-test.yml"),
        PurePosixPath("py/sgconfig.yaml"),
        PurePosixPath("py/rules/bare.yml"),
        PurePosixPath("py/rules/dotted.name.yml"),
        PurePosixPath("py/rules/notes.md"),
        PurePosixPath("py/rules/deep/inner.yml"),
        PurePosixPath("py/tests/dotted.name-test.yml"),
        PurePosixPath("py/tests/orphan-test.yml"),
        PurePosixPath("py/utils/shared.yml"),
        PurePosixPath("loose/rules/free.yml"),
    )
    found = ast_grep.rules(iter(paths))
    shared = (
        PurePosixPath("py/sgconfig.yaml"),
        PurePosixPath("py/rules/notes.md"),
        PurePosixPath("py/rules/deep/inner.yml"),
        PurePosixPath("py/tests/orphan-test.yml"),
        PurePosixPath("py/utils/shared.yml"),
    )
    assert found == ast_grep.Rules(
        configs=FrozenOrderedDict.of({
            PurePosixPath("rules/top.yml"): PurePosixPath("sgconfig.yml"),
            PurePosixPath("py/rules/bare.yml"): PurePosixPath(
                "py/sgconfig.yaml"
            ),
            PurePosixPath("py/rules/dotted.name.yml"): PurePosixPath(
                "py/sgconfig.yaml"
            ),
        }),
        reads=FrozenOrderedDict.of({
            PurePosixPath("rules/top.yml"): FrozenList((
                PurePosixPath("tests/top-test.yml"),
                PurePosixPath("sgconfig.yml"),
                *shared,
                PurePosixPath("loose/rules/free.yml"),
            )),
            PurePosixPath("py/rules/bare.yml"): FrozenList(shared),
            PurePosixPath("py/rules/dotted.name.yml"): FrozenList((
                PurePosixPath("py/tests/dotted.name-test.yml"),
                *shared,
            )),
        }),
    )


def test_a_named_exception_excuses_only_the_rust_items_it_names() -> None:
    excepted = entry("src/a.rs", rule=RULE) + 'names = ["Shell.ask"]\n'
    found = judged(
        match_at(2),
        match_at(6),
        match_at(11),
        files=("src/a.rs",),
        exceptions=excepted,
        items=RUST_ITEMS,
    )
    assert found == (
        Finding(
            rule=RULE,
            message=MESSAGE,
            path=PurePosixPath("src/a.rs"),
            line=7,
        ),
        Finding(
            rule=RULE,
            message=MESSAGE,
            path=PurePosixPath("src/a.rs"),
            line=12,
        ),
    )


def test_a_match_outside_every_item_is_not_excused_by_names() -> None:
    excepted = entry("src/a.rs", rule=RULE) + 'names = ["top"]\n'
    found = judged(
        match_at(10),
        match_at(13),
        files=("src/a.rs",),
        exceptions=excepted,
        items=RUST_ITEMS,
    )
    assert found == (
        Finding(
            rule=RULE,
            message=MESSAGE,
            path=PurePosixPath("src/a.rs"),
            line=14,
        ),
    )


def test_a_named_item_without_a_match_is_stale() -> None:
    excepted = entry("src/a.rs", rule=RULE) + 'names = ["Shell.ask", "gone"]\n'
    (stale,) = judged(
        match_at(2),
        files=("src/a.rs",),
        exceptions=excepted,
        items=RUST_ITEMS,
    )
    assert stale.message == (
        f"(src/a.rs, {RULE}) names `gone`, which matches no finding; fix:"
        " remove the name"
    )


def test_an_impl_s_trait_is_named_under_the_impl_s_type() -> None:
    excepted = entry("src/a.rs", rule=RULE) + 'names = ["Config.Deserialize"]\n'
    found = judged(
        match_at(14, 10),
        match_at(17, 11),
        files=("src/a.rs",),
        exceptions=excepted,
        items=RUST_ITEMS,
    )
    assert found == (
        Finding(
            rule=RULE,
            message=MESSAGE,
            path=PurePosixPath("src/a.rs"),
            line=18,
        ),
    )


def test_an_item_that_binds_no_name_reports_its_line() -> None:
    found = judged_result(match_at(2), files=("src/a.rs",), items=(record(),))
    assert isinstance(found, Err)
    assert found.error.message.startswith(
        "item line 1: Invalid JSON for ItemRecord: metaVariables: missing",
    )
