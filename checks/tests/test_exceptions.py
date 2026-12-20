from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
import tomli_w
from hypothesis import given, strategies
from standards_testkit.fixes import (
    assert_each_names_the_fix,
    assert_names_the_fix,
)
from standards_testkit.helpers import entry, load, ok
from std.codec import as_type, toml
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.result import Err, Ok, Result
from std.schema import Malformed

import checks.base.exceptions
from checks.base.catalog import (
    RULE_FAMILY,
    ExceptionPolicy,
    Rule,
    catalog,
    validate,
)
from checks.base.exceptions import (
    AstGrepRule,
    Count,
    ExceptionEntry,
    Exceptions,
    Issue,
    PythonExceptionKey,
    RuleId,
    RuleKey,
    StructureKey,
    defines_rule,
    python_finding_key,
    ratcheted,
    read_python_key,
)
from checks.base.globs import declared_globs
from checks.base.items import UNNAMED
from checks.runtime.payloads import ExceptionDocument, exceptions_file
from checks.runtime.schemas import decode_definition, decode_rule
from tests.texts import glob

CATALOGS: Final = FrozenOrderedDict.of({"go": catalog("go", entries=())})

NEEDS: Final = (
    "needs a path, a rule and a reason; fix: give it a non-empty `path`,"
    " `rule` and `reason`"
)


def exceptions_for(excepted: str) -> Exceptions:
    return load(entry("src/**", rule=excepted))


@pytest.mark.parametrize(
    ("excepted", "rule", "path"),
    FrozenList((
        ("E501", "E501", PurePosixPath("src/a/b.py")),
        ("PUR001", "PUR001:attrs.x", PurePosixPath("src/a.py")),
        ("PUR003", "PUR003", PurePosixPath("src/a.py")),
        ("PUR001:attrs", "PUR001:attrs", PurePosixPath("src/a.py")),
        ("PUR001:attrs", "PUR001:attrs.x", PurePosixPath("src/a.py")),
        ("api", "api", PurePosixPath("src/lib.rs")),
        ("shell", "shell", PurePosixPath("src/main.rs")),
        ("STR002", "STR002:Class.method", PurePosixPath("src/a.py")),
        (
            "STR002:Class.method",
            "STR002:Class.method",
            PurePosixPath("src/a.py"),
        ),
        ("for-range-len", "for-range-len", PurePosixPath("src/a.py")),
    )),
)
def test_an_exception_covers_its_rule_in_matching_paths(
    excepted: str,
    rule: str,
    path: PurePosixPath,
) -> None:
    assert exceptions_for(excepted).covers(rule, path=path, item=UNNAMED)


@pytest.mark.parametrize(
    ("excepted", "rule", "path"),
    FrozenList((
        ("E501", "E502", PurePosixPath("src/a/b.py")),
        ("E501", "E501", PurePosixPath("tests/a.py")),
        ("drift:tool", "drift:tool.ruff", PurePosixPath("src/a.py")),
        ("PUR001", "PUR002:attrs", PurePosixPath("src/a.py")),
        ("PUR001:attrs", "PUR001:attrsx", PurePosixPath("src/a.py")),
        ("PUR001:attrs", "PUR001", PurePosixPath("src/a.py")),
        ("PUR001:attrs", "PUR001:attrs", PurePosixPath("tests/a.py")),
        ("shell", "api", PurePosixPath("src/lib.rs")),
        ("api", "shell", PurePosixPath("src/lib.rs")),
        ("STR002:f", "STR002:g", PurePosixPath("src/a.py")),
        ("STR002:f", "STR002:f.inner", PurePosixPath("src/a.py")),
        ("STR002:f", "STR001:f", PurePosixPath("src/a.py")),
        ("STR002:f", "STR002", PurePosixPath("src/a.py")),
    )),
)
def test_an_exception_leaves_other_rules_and_paths(
    excepted: str,
    rule: str,
    path: PurePosixPath,
) -> None:
    assert not exceptions_for(excepted).covers(rule, path=path, item=UNNAMED)


def parse_entry(
    index: int,
    fields: toml.Value,
) -> Result[ExceptionEntry, Issue]:
    document = ok(
        as_type[ExceptionDocument](
            FrozenOrderedDict.of({"exception": (fields,)})
        )
    )
    (table,) = exceptions_file(document).tables
    return checks.base.exceptions.parse_entry(index, entry=table)


def test_parse_entry_strips_fields() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": " src/** ",
        "rule": " E501",
        "reason": "long ",
    })
    assert parse_entry(0, fields) == Ok(
        ExceptionEntry(path=glob("src/**"), rule="E501", reason="long"),
    )


def test_parse_entry_rejects_unknown_keys_in_order() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "a",
        "rule": "b",
        "reason": "c",
        "zeta": 1,
        "alpha": 2,
    })
    issue = Issue(
        location="exceptions.toml",
        message=(
            "exception 3 has unknown keys: alpha, zeta; fix: remove them,"
            " leaving only path, rule, reason, count, names, binaries,"
            " dependencies and allowance"
        ),
    )
    assert parse_entry(2, fields) == Err(issue)
    assert_names_the_fix(issue.message)


def test_parse_entry_reports_a_path_that_is_no_glob() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "../a.py",
        "rule": "b",
        "reason": "c",
    })
    issue = Issue(
        location="exceptions.toml",
        message=(
            "exception 1 has the path `../a.py`, which has an empty, `.` or"
            " `..` segment; fix: give a relative glob of `/`-separated names,"
            " such as `src/**`"
        ),
    )
    assert parse_entry(0, fields) == Err(issue)
    assert_names_the_fix(issue.message)


def test_an_unused_exception_keeps_the_names_it_covers() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "a.py",
        "rule": "unused",
        "reason": "r",
        "names": FrozenList((
            " ReadableMapping.keys",
            "ReadableMapping.values",
        )),
    })
    assert parse_entry(0, fields) == Ok(
        ExceptionEntry(
            path=glob("a.py"),
            rule="unused",
            reason="r",
            names=FrozenList((
                "ReadableMapping.keys",
                "ReadableMapping.values",
            )),
        ),
    )


@pytest.mark.parametrize(
    "names",
    FrozenList((
        FrozenList(),
        FrozenList(("ReadableMapping.keys", " ")),
        FrozenList(("ReadableMapping.keys", 1)),
        "ReadableMapping.keys",
        FrozenList(("12",)),
        FrozenList(("src/x.py:4",)),
        FrozenList(("ReadableMapping..keys",)),
    )),
)
def test_names_must_be_a_list_of_item_paths(names: toml.Value) -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "a.py",
        "rule": "unused",
        "reason": "r",
        "names": names,
    })
    issue = Issue(
        location="exceptions.toml",
        message=(
            "exception 2 needs `names` as a list of dotted item paths such as"
            " `Class.method` or `Type.Trait`; fix: give each name as an"
            " item path, or remove `names`"
        ),
    )
    assert parse_entry(1, fields) == Err(issue)
    assert_names_the_fix(issue.message)


def test_a_counted_exception_keeps_its_count() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "game/**",
        "rule": "game-boundary",
        "reason": "r",
        "count": 41,
    })
    assert parse_entry(0, fields) == Ok(
        ExceptionEntry(
            path=glob("game/**"),
            rule="game-boundary",
            reason="r",
            count=Count(41),
        ),
    )


@pytest.mark.parametrize(
    "literal", FrozenList(("0", "-3", '"many"', "1.5", "true", '"2"'))
)
def test_a_count_must_be_a_whole_number_of_at_least_one(
    literal: str,
) -> None:
    exceptions = load(entry("a.rs", rule="api") + f"count = {literal}\n")
    assert exceptions.entries == ()
    (reported,) = exceptions.problems
    issue = Issue(
        location="exceptions.toml",
        message=(
            "exception 1 needs `count` as a whole number of at least 1, the"
            " findings the row waives; fix: write the number of findings, or"
            " remove `count`"
        ),
    )
    assert reported == issue
    assert_names_the_fix(issue.message)


def test_a_count_on_a_rule_other_than_an_ast_grep_rule_is_refused() -> None:
    exceptions = load(entry("a.py", rule="unused") + "count = 2\n")
    assert validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(("a.py",)),
        attributes=(),
    ) == (
        Issue(
            location="exceptions.toml (a.py, unused)",
            message=(
                "counts findings, but only ast-grep rules count their findings"
                " against a row; fix: remove `count`"
            ),
        ),
    )


def test_a_count_on_an_ast_grep_rule_is_valid() -> None:
    rules = catalog("fake", entries=(RULE_FAMILY,))
    exceptions = load(entry("a.rs", rule="api") + "count = 2\n")
    assert not validate(
        rules,
        exceptions=exceptions,
        files=FrozenList(("a.rs",)),
        attributes=(),
        defined=(RuleKey(rule_id=RuleId("api")),),
    )


def test_a_manifest_exception_keeps_its_binaries_and_dependencies() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "package.json",
        "rule": "unused",
        "reason": "r",
        "binaries": FrozenList(("wasm-pack",)),
        "dependencies": FrozenList((" @a/b",)),
    })
    assert parse_entry(0, fields) == Ok(
        ExceptionEntry(
            path=glob("package.json"),
            rule="unused",
            reason="r",
            binaries=FrozenList(("wasm-pack",)),
            dependencies=FrozenList(("@a/b",)),
        ),
    )


@pytest.mark.parametrize("key", FrozenList(("binaries", "dependencies")))
def test_manifest_names_must_be_a_list_of_names(key: str) -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "package.json",
        "rule": "unused",
        "reason": "r",
        key: FrozenList(("a", " ")),
    })
    issue = Issue(
        location="exceptions.toml",
        message=(
            f"exception 1 needs `{key}` as a list of the package.json's {key}"
            f" such as `wasm-pack`; fix: give each as a non-empty string, or"
            f" remove `{key}`"
        ),
    )
    assert parse_entry(0, fields) == Err(issue)
    assert_names_the_fix(issue.message)


def test_a_manifest_exception_covers_no_finding_on_its_path() -> None:
    (listed,) = load(
        entry("package.json", rule="unused") + 'binaries = ["wasm-pack"]\n',
    ).entries
    assert not listed.covers(
        "unused", path=PurePosixPath("package.json"), item=UNNAMED
    )


def test_any_rule_s_exception_keeps_the_names_it_covers() -> None:
    fields: toml.Value = FrozenOrderedDict.of({
        "path": "a.py",
        "rule": "E501",
        "reason": "r",
        "names": FrozenList(("f",)),
    })
    assert parse_entry(0, fields) == Ok(
        ExceptionEntry(
            path=glob("a.py"),
            rule="E501",
            reason="r",
            names=FrozenList(("f",)),
        ),
    )


@pytest.mark.parametrize(
    "fields",
    FrozenList((
        FrozenOrderedDict.of({"path": "a", "rule": "b"}),
        FrozenOrderedDict.of({"path": "a", "rule": "b", "reason": " "}),
        FrozenOrderedDict.of({"path": "a", "rule": 1, "reason": "c"}),
        "not a table",
    )),
)
def test_parse_entry_needs_all_fields(fields: toml.Value) -> None:
    issue = Issue(location="exceptions.toml", message=f"exception 1 {NEEDS}")
    assert parse_entry(0, fields) == Err(issue)
    assert_names_the_fix(issue.message)


def test_load_without_a_file() -> None:
    exceptions = load(None)
    assert exceptions.entries == ()
    assert exceptions.problems == ()


def test_load_reports_invalid_toml() -> None:
    exceptions = load("[[exception]\n")
    assert exceptions.entries == ()
    (problem,) = exceptions.problems
    assert problem.location == "exceptions.toml"
    assert problem.message.startswith("invalid TOML: ")
    assert problem.message.endswith(
        "; fix: correct the TOML where the error points",
    )
    assert_names_the_fix(problem.message)


def test_load_keeps_entries_and_reports_problems_in_order() -> None:
    text = (
        entry("a/**", rule="E501", reason="x")
        + "[[exception]]\npath = 'b'\n"
        + entry("c", rule="F401", reason="y")
        + "[other]\n[more]\n"
    )
    exceptions = load(text)
    assert exceptions.entries == (
        ExceptionEntry(path=glob("a/**"), rule="E501", reason="x"),
        ExceptionEntry(path=glob("c"), rule="F401", reason="y"),
    )
    assert isinstance(exceptions.entries, FrozenList)
    assert exceptions.problems == (
        Issue(location="exceptions.toml", message=f"exception 2 {NEEDS}"),
        Issue(
            location="exceptions.toml",
            message="unknown table `other`; fix: remove it",
        ),
        Issue(
            location="exceptions.toml",
            message="unknown table `more`; fix: remove it",
        ),
    )
    assert_each_names_the_fix(exceptions.problems)


def test_a_rule_excepted_twice_is_shaped_wrong() -> None:
    once = entry("a.py", rule="unused", reason="x") + "names = ['f', 'g']\n"
    assert load(once + entry("b.py", rule="E501", reason="y")).problems == ()
    (problem,) = load(once + entry("b.py", rule="unused", reason="z")).problems
    assert problem == Issue(
        location="exceptions.toml",
        message=(
            "rule `unused` has 2 exceptions, so the rule is shaped wrong; fix:"
            " reshape the rule or the code until it needs at most one"
        ),
    )


@pytest.mark.parametrize(
    ("language", "rule", "expected"),
    FrozenList((("go", "lint/eslint/no-bitwise", ""),)),
)
def test_kind(language: str, rule: str, expected: str) -> None:
    found = CATALOGS.get(language)
    assert found is not None
    assert found.kind(rule) == expected


@pytest.mark.parametrize(
    ("text", "key"),
    FrozenList((
        ("STR001", StructureKey(code="STR001")),
        ("STR001:A.method", StructureKey(code="STR001", qualifier="A.method")),
        ("STR002", StructureKey(code="STR002")),
        ("STR002:A.method", StructureKey(code="STR002", qualifier="A.method")),
        ("for-range-len", RuleKey(rule_id=RuleId("for-range-len"))),
    )),
)
def test_python_exception_keys_round_trip(
    text: str,
    key: PythonExceptionKey,
) -> None:
    assert read_python_key(text) == key
    assert key.written() == text


def test_typed_findings_match_only_the_named_function_or_the_file() -> None:
    loaded = load(
        entry("src/qualified.py", rule="STR001:C.method")
        + entry("src/file_wide.py", rule="STR002")
        + entry("src/matcher.py", rule="for-range-len"),
    )
    assert loaded.covers(
        StructureKey(code="STR001", qualifier="C.method"),
        path=PurePosixPath("src/qualified.py"),
        item=UNNAMED,
    )
    assert not loaded.covers(
        StructureKey(code="STR001", qualifier="C.method.inner"),
        path=PurePosixPath("src/qualified.py"),
        item=UNNAMED,
    )
    assert not loaded.covers(
        StructureKey(code="STR002", qualifier="C.method"),
        path=PurePosixPath("src/qualified.py"),
        item=UNNAMED,
    )
    assert loaded.covers(
        StructureKey(code="STR002", qualifier="f"),
        path=PurePosixPath("src/file_wide.py"),
        item=UNNAMED,
    )
    assert loaded.covers(
        StructureKey(code="STR002", qualifier="f.inner"),
        path=PurePosixPath("src/file_wide.py"),
        item=UNNAMED,
    )
    assert not loaded.covers(
        StructureKey(code="STR002", qualifier="f"),
        path=PurePosixPath("src/other.py"),
        item=UNNAMED,
    )
    assert loaded.covers(
        RuleKey(rule_id=RuleId("for-range-len")),
        path=PurePosixPath("src/matcher.py"),
        item=UNNAMED,
    )
    assert not loaded.covers(
        RuleKey(rule_id=RuleId("other-rule")),
        path=PurePosixPath("src/matcher.py"),
        item=UNNAMED,
    )


def test_unparseable_structure_finding_does_not_match_file_wide_rule() -> None:
    assert not exceptions_for("STR001").covers(
        "STR001:",
        path=PurePosixPath("src/a.py"),
        item=UNNAMED,
    )


def test_every_malformed_entry_is_a_problem() -> None:
    loaded = load(
        entry("", rule="E501")
        + entry("a.py", rule="")
        + entry("a.py", rule="E1"),
    )
    assert len(loaded.problems) == 2
    assert len(loaded.entries) == 1


def test_a_structure_finding_is_keyed_by_its_scope() -> None:
    assert python_finding_key("STR001", scope="C.f") == StructureKey(
        code="STR001",
        qualifier="C.f",
    )
    assert python_finding_key("rules", scope="rule") == RuleKey(
        rule_id=RuleId("rule"),
    )
    assert python_finding_key("E501", scope="") == "E501"
    assert python_finding_key("PUR001", scope="f") == "PUR001:f"


def test_an_entry_naming_a_rule_no_exception_covers_is_refused() -> None:
    rules = catalog(
        "rust",
        entries=(
            Rule(
                kind="api",
                statement="A public API takes only data.",
                exceptions=ExceptionPolicy.FORBID,
            ),
        ),
    )
    exceptions = load(
        entry("src/a.rs", rule="api") + entry("src/a.rs", rule="mode"),
    )
    issues = validate(
        rules,
        exceptions=exceptions,
        files=FrozenList(("src/a.rs",)),
        attributes=(),
    )
    assert issues == (
        Issue(
            location="exceptions.toml (src/a.rs, api)",
            message=(
                "names a rule no exception can cover; fix: change the code to"
                " pass the rule, and remove the entry"
            ),
        ),
    )


UNUSED_RULES: Final = catalog(
    "fake",
    entries=(Rule(kind="unused", statement="Every item is used."),),
    named=declared_globs(("**/*.py",)),
)


@pytest.mark.parametrize("other", FrozenList(("src/b.ts", "src/package.json")))
def test_names_over_a_file_vulture_does_not_read_are_refused(
    other: str,
) -> None:
    exceptions = load(entry("src/*", rule="unused") + 'names = ["f"]\n')
    issues = validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(("src/a.py", other)),
        attributes=(),
    )
    assert issues == (
        Issue(
            location="exceptions.toml (src/*, unused)",
            message=(
                f"names items, but `unused` names no item in `{other}`; fix:"
                " narrow the path to files whose `unused` findings name an"
                " item, or remove `names`"
            ),
        ),
    )


def test_an_entry_without_names_may_cover_several_manifests() -> None:
    exceptions = load(entry("*/package.json", rule="unused"))
    files = ("a/package.json", "b/package.json")
    assert not validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(files),
        attributes=(),
    )


def test_binaries_over_several_manifests_are_refused_with_the_fix() -> None:
    exceptions = load(
        entry("*/package.json", rule="unused") + 'binaries = ["a"]\n',
    )
    files = ("a/package.json", "b/package.json")
    assert validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(files),
        attributes=(),
    ) == (
        Issue(
            location="exceptions.toml (*/package.json, unused)",
            message=(
                "lists a package.json's binaries and dependencies, which knip"
                " ignores in one workspace, and its path covers"
                " `a/package.json`, `b/package.json`; fix: point the path at"
                " one package.json"
            ),
        ),
    )


def test_dependencies_over_a_source_file_are_refused() -> None:
    exceptions = load(entry("a.ts", rule="unused") + 'dependencies = ["a"]\n')
    (issue,) = validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(("a.ts",)),
        attributes=(),
    )
    assert issue.message.startswith("lists a package.json's binaries")


def test_binaries_on_another_rule_are_refused_with_the_fix() -> None:
    rules = catalog(
        "fake",
        entries=(
            Rule(kind="unused", statement="Every item is used."),
            Rule(kind="dupe", statement="No copies."),
        ),
    )
    exceptions = load(entry("package.json", rule="dupe") + 'binaries = ["a"]\n')
    assert validate(
        rules,
        exceptions=exceptions,
        files=FrozenList(("package.json",)),
        attributes=(),
    ) == (
        Issue(
            location="exceptions.toml (package.json, dupe)",
            message=(
                "lists binaries or dependencies, which only `unused` reads;"
                " fix: remove `binaries` and `dependencies`"
            ),
        ),
    )


def test_exact_binaries_and_dependencies_over_one_manifest_are_valid() -> None:
    exceptions = load(
        entry("package.json", rule="unused")
        + 'binaries = ["wasm-pack"]\ndependencies = ["@a/b"]\n',
    )
    assert not validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(("package.json",)),
        attributes=(),
    )


def test_a_pattern_name_over_one_manifest_is_refused_with_the_fix() -> None:
    exceptions = load(
        entry("package.json", rule="unused") + 'dependencies = ["@a/*"]\n',
    )
    assert validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(("package.json",)),
        attributes=(),
    ) == (
        Issue(
            location="exceptions.toml (package.json, unused)",
            message=(
                "lists `@a/*`, which knip reads as a pattern; fix: name the"
                " binary or dependency exactly"
            ),
        ),
    )


def test_guidance_alone_cannot_establish_a_rule_for_an_exception() -> None:
    header = "id: tidy\nlanguage: python\nseverity: hint\n"
    assert ok(decode_definition(header)).get("id") == RuleId("tidy")
    assert isinstance(decode_rule(header), Err)
    assert isinstance(decode_rule(header + "rule: scalar\n"), Err)
    assert ok(decode_rule(header + "rule:\n  pattern: x\n")) == AstGrepRule(
        id=RuleId("tidy")
    )


def test_a_rule_definition_defines_only_the_rule_it_names() -> None:
    assert defines_rule(
        Ok(AstGrepRule(id=RuleId("tidy"))),
        key=RuleKey(rule_id=RuleId("tidy")),
    )
    assert not defines_rule(
        Ok(AstGrepRule(id=RuleId("other"))),
        key=RuleKey(rule_id=RuleId("tidy")),
    )
    assert not defines_rule(
        Err(Malformed(message="bad")),
        key=RuleKey(rule_id=RuleId("tidy")),
    )


def test_names_over_one_python_file_are_valid() -> None:
    exceptions = load(entry("src/a.py", rule="unused") + 'names = ["f"]\n')
    assert not validate(
        UNUSED_RULES,
        exceptions=exceptions,
        files=FrozenList(("src/a.py",)),
        attributes=(),
    )


def test_paths_lists_the_paths_of_the_entries_for_a_rule() -> None:
    exceptions = load(
        entry("a_*", rule="flaky")
        + entry("src/b.rs", rule="api")
        + entry("c", rule="flaky"),
    )
    assert FrozenList(exceptions.paths("flaky")) == (glob("a_*"), glob("c"))
    assert FrozenList(exceptions.paths("mode")) == ()


def counted_rows(*counts: tuple[str, int]) -> Exceptions:
    return load(
        "".join(
            entry(path, rule="tidy") + f"count = {count}\n"
            for path, count in counts
        ),
    )


def ratchet_messages(
    before: Exceptions,
    *,
    after: Exceptions,
) -> Iterator[str]:
    return (
        issue.message
        for issue in ratcheted(before.entries, after=after.entries)
    )


@pytest.mark.parametrize("later", FrozenList((3, 2)))
def test_a_count_that_holds_or_falls_passes_the_ratchet(later: int) -> None:
    before = counted_rows(("a/**", 3))
    assert not FrozenList(
        ratchet_messages(before, after=counted_rows(("a/**", later)))
    )


def test_a_raised_count_fails_the_ratchet_with_both_counts() -> None:
    issues = FrozenList(
        ratcheted(
            counted_rows(("a/**", 3)).entries,
            after=counted_rows(("a/**", 4)).entries,
        )
    )
    assert issues == (
        Issue(
            location="exceptions.toml (a/**, tidy)",
            message=(
                "raises `count` from 3 to 4 since HEAD's first parent; fix:"
                " change the code until the rule finds 3 or fewer, and write"
                " that count"
            ),
        ),
    )
    assert_each_names_the_fix(issues)


def test_an_added_counted_row_fails_the_ratchet() -> None:
    before = counted_rows(("a/**", 3))
    after = counted_rows(("a/**", 3), ("b/**", 1))
    assert FrozenList(ratchet_messages(before, after=after)) == (
        (
            "adds a counted row with `count = 1`, which HEAD's first parent lacks;"
            " fix: change the code to pass the rule, or remove the row"
        ),
    )


def test_counting_an_uncounted_row_passes_the_ratchet() -> None:
    before = load(entry("a/**", rule="tidy"))
    assert not FrozenList(
        ratchet_messages(before, after=counted_rows(("a/**", 3)))
    )


def test_counted_rows_may_share_a_rule() -> None:
    assert not counted_rows(("a/**", 3), ("b/**", 1)).problems


def test_an_uncounted_row_beside_counted_rows_keeps_the_limit() -> None:
    loaded = load(
        entry("c/**", rule="tidy")
        + entry("d/**", rule="tidy")
        + entry("a/**", rule="tidy")
        + "count = 3\n",
    )
    assert FrozenList(issue.message for issue in loaded.problems) == (
        (
            "rule `tidy` has 2 exceptions, so the rule is shaped wrong; fix:"
            " reshape the rule or the code until it needs at most one"
        ),
    )


def listed_fields(entry: ExceptionEntry) -> FrozenOrderedDict[str, toml.Value]:
    lists = FrozenList[tuple[str, OrderedSequence[str]]]((
        ("names", entry.names),
        ("binaries", entry.binaries),
        ("dependencies", entry.dependencies),
    ))
    counted = (("count", entry.count),) if entry.count is not None else ()
    return FrozenOrderedDict((
        *((key, FrozenList(values)) for key, values in lists if values),
        *counted,
    ))


def rendered(entry: ExceptionEntry) -> str:
    fields = FrozenOrderedDict((
        ("path", str(entry.path)),
        ("rule", entry.rule),
        ("reason", entry.reason),
        *listed_fields(entry).items(),
    ))
    return tomli_w.dumps(
        FrozenOrderedDict((("exception", FrozenList((fields,))),)),
    )


@given(strategies.from_type(ExceptionEntry))
def test_an_exceptions_table_reads_back_the_entry_it_renders(
    excepted: ExceptionEntry,
) -> None:
    assert load(rendered(excepted)) == Exceptions(
        entries=FrozenList((excepted,)),
        problems=FrozenList(),
    )
