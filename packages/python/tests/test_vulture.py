from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base import values
from checks.base.exceptions import EXCEPTIONS
from checks.base.values import Outcome
from standards_python.languages import unused
from standards_python.rules.vulture import (
    Finding,
    SweepPairing,
    Swept,
    filter_vulture,
    finding_of,
    items,
    pairs_tests,
    run_by_pytest,
    swept_outcome,
    vulture_texts,
)
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import dotted, entry, lines, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, to
lazy from checks.base.sides import Side


def swept(
    texts: OrderedMapping[PurePosixPath, str],
    report: str,
    side: Side,
    *paths: PurePosixPath,
) -> Outcome:
    ran = Swept(
        side=side,
        paths=FrozenList(paths),
        report=report,
    )
    exceptions = load(texts.get(EXCEPTIONS))
    return filter_vulture(ran, texts=texts, exceptions=exceptions)


def test_filter_vulture_drops_findings_in_files_excepted_from_unused() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry("app/shell/**", rule="unused")
        + entry("app/core.py", rule="mutation"),
    })
    stdin = (
        "app/shell/cli.py:3: unused function 'main' (60% confidence)\n"
        "app\\shell\\io.py:9: unused variable 'x' (60% confidence)\n"
        "app/core.py:5: unused function 'f' (60% confidence)\n"
    )
    outcome = swept(texts, stdin, "sources")
    assert lines(outcome) == (
        "app/core.py:5: unused function 'f' (60% confidence)",
    )


TEST_MODULE: Final = """\
def setup_module():
    pass


def test_runs():
    pass


class TestRuns:
    def setup_method(self):
        pass

    def test_runs(self):
        pass


def helper():
    pass
"""
RUN_BY_PYTEST: Final = (
    "1: unused function 'setup_module'",
    "5: unused function 'test_runs'",
    "9: unused class 'TestRuns'",
    "10: unused method 'setup_method'",
    "13: unused method 'test_runs'",
)
HELPER: Final = "17: unused function 'helper'"


def filtered_tests(path: PurePosixPath) -> FrozenList[str]:
    stdin = "".join(
        f"{path}:{finding} (60% confidence)\n"
        for finding in (*RUN_BY_PYTEST, HELPER)
    )
    outcome = swept(
        FrozenOrderedDict.of({path: TEST_MODULE}), stdin, "tests", path
    )
    return lines(
        outcome,
    )


def test_filter_vulture_drops_what_pytest_runs_in_a_test_module() -> None:
    assert filtered_tests(PurePosixPath("tests/test_a.py")) == (
        f"tests/test_a.py:{HELPER} (60% confidence)",
    )


def test_filter_vulture_keeps_test_names_in_a_module_pytest_never_collects() -> (
    None
):
    path = PurePosixPath("tests/helpers.py")
    assert filtered_tests(path) == FrozenList(
        f"{path}:{finding} (60% confidence)"
        for finding in (*RUN_BY_PYTEST, HELPER)
    )


UNCOLLECTED: Final = """\
class Helper:
    def test_method(self):
        pass


def outer():
    def test_inner():
        pass
"""
UNCOLLECTED_FINDINGS: Final = (
    "1: unused class 'Helper'",
    "2: unused method 'test_method'",
    "6: unused function 'outer'",
    "7: unused function 'test_inner'",
)


def test_filter_vulture_keeps_test_names_pytest_never_collects_in_a_test_module() -> (
    None
):
    path = PurePosixPath("tests/test_mod.py")
    found = FrozenList(
        f"{path}:{finding} (60% confidence)" for finding in UNCOLLECTED_FINDINGS
    )
    stdin = "".join(f"{finding}\n" for finding in found)
    outcome = swept(
        FrozenOrderedDict.of({path: UNCOLLECTED}), stdin, "tests", path
    )
    assert (
        lines(
            outcome,
        )
        == found
    )


NESTED_TEST_CLASS: Final = """\
class TestOuter:
    class TestInner:
        def test_runs(self):
            pass
"""


def test_filter_vulture_drops_a_test_class_pytest_collects_in_a_test_class() -> (
    None
):
    path = PurePosixPath("tests/test_nested.py")
    stdin = (
        f"{path}:1: unused class 'TestOuter' (60% confidence)\n"
        f"{path}:2: unused class 'TestInner' (60% confidence)\n"
        f"{path}:3: unused method 'test_runs' (60% confidence)\n"
    )
    outcome = swept(
        FrozenOrderedDict.of({path: NESTED_TEST_CLASS}),
        stdin,
        "tests",
        path,
    )
    assert (
        lines(
            outcome,
        )
        == ()
    )


def test_filter_vulture_reads_the_modules_pytest_collects() -> None:
    sources = FrozenOrderedDict.of({
        PurePosixPath("tests/test_a.py"): "",
        PurePosixPath("tests/helpers.py"): "",
    })
    assert vulture_texts(
        sources, exceptions=load(None)
    ) == FrozenOrderedDict.of({PurePosixPath("tests/test_a.py"): ""})


PLUGIN: Final = """\
import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "slow")


def helper():
    pass
"""


@pytest.mark.parametrize(
    "path",
    FrozenList((
        PurePosixPath("tools/plugin.py"),
        PurePosixPath("src/app/plugin.py"),
    )),
)
def test_filter_vulture_drops_a_pytest_hook_in_a_plugin_pytest_never_collects(
    path: PurePosixPath,
) -> None:
    stdin = (
        f"{path}:4: unused function 'pytest_configure' (60% confidence)\n"
        f"{path}:8: unused function 'helper' (60% confidence)\n"
    )
    outcome = swept(
        FrozenOrderedDict.of({path: PLUGIN}), stdin, "sources", path
    )
    assert lines(
        outcome,
    ) == (f"{path}:8: unused function 'helper' (60% confidence)",)


PLUGIN_CLASS: Final = """\
import pytest


class Recorder:
    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        pass

    def helper(self) -> None:
        pass
"""


@pytest.mark.parametrize(
    "path",
    FrozenList((
        PurePosixPath("tools/plugin.py"),
        PurePosixPath("src/app/plugin.py"),
    )),
)
def test_filter_vulture_drops_a_pytest_hook_method_on_a_plugin_class(
    path: PurePosixPath,
) -> None:
    hook = (
        f"{path}:5: unused method 'pytest_runtest_logreport' (60% confidence)"
    )
    argument = f"{path}:5: unused variable 'report' (100% confidence)"
    helper = f"{path}:8: unused method 'helper' (60% confidence)"
    outcome = swept(
        FrozenOrderedDict.of({path: PLUGIN_CLASS}),
        f"{hook}\n{argument}\n{helper}\n",
        "sources",
        path,
    )
    assert lines(
        outcome,
    ) == (argument, helper)


def test_unused_sweep_includes_plugin_source_when_classifying_hooks() -> None:
    path = PurePosixPath("src/app/plugin.py")
    outcome = unused.swept(
        "sources",
        paths=FrozenList((path,)),
        reach=unused.Reach(
            callers=FrozenList(), tests=None, loaded=FrozenList()
        ),
        sources=FrozenOrderedDict.of({path: PLUGIN_CLASS}),
        excepted=load(None),
    )
    assert lines(outcome) == (
        f"{path}:4: unused class 'Recorder' (60% confidence)",
        f"{path}:5: unused variable 'report' (100% confidence)",
        f"{path}:8: unused method 'helper' (60% confidence)",
    )


NESTED_HOOK: Final = """\
def outer():
    def pytest_configure(config):
        pass
"""


def test_filter_vulture_keeps_a_hook_name_nested_in_a_function() -> None:
    path = PurePosixPath("tools/plugin.py")
    found = f"{path}:2: unused function 'pytest_configure' (60% confidence)"
    outcome = swept(
        FrozenOrderedDict.of({path: NESTED_HOOK}),
        f"{found}\n",
        "sources",
        path,
    )
    assert lines(
        outcome,
    ) == (found,)


ORDERED: Final = PurePosixPath("src/ordered/_ordered.py")
ORDERED_SOURCE: Final = """\
class OrderedMapping:
    def keys(self):
        return ()

    @property
    def values(self):
        return ()


def _never_called():
    return 1
"""
KEYS: Final = f"{ORDERED}:2: unused method 'keys' (60% confidence)"
VALUES: Final = f"{ORDERED}:5: unused property 'values' (60% confidence)"
NEVER_CALLED: Final = (
    f"{ORDERED}:10: unused function '_never_called' (60% confidence)"
)


def named_entry(pattern: str, names: Iterable[str]) -> str:
    return (
        entry(pattern, rule="unused")
        + f"names = {dumps(FrozenList(names), default=dict)}\n"
    )


def filtered(
    names: Iterable[str],
    findings: Iterable[str],
    read: Iterable[PurePosixPath],
) -> Outcome:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: named_entry(ORDERED.as_posix(), names),
        ORDERED: ORDERED_SOURCE,
    })
    stdin = "".join(f"{finding}\n" for finding in findings)
    return swept(texts, stdin, "sources", *read)


def test_filter_vulture_reads_the_files_a_named_exception_covers() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: named_entry("src/**", ("A.f",)),
    })
    sources = FrozenOrderedDict.of({
        PurePosixPath("src/a.py"): "",
        PurePosixPath("tests/b.py"): "",
    })
    exceptions = load(texts.get(EXCEPTIONS))
    assert vulture_texts(
        sources, exceptions=exceptions
    ) == FrozenOrderedDict.of({PurePosixPath("src/a.py"): ""})


def test_an_exception_naming_an_item_drops_only_that_items_findings() -> None:
    findings = (KEYS, VALUES, NEVER_CALLED)
    outcome = filtered(("OrderedMapping.keys",), findings, (ORDERED,))
    assert lines(outcome) == (VALUES, NEVER_CALLED)


def test_a_name_qualifies_a_decorated_item_by_its_class() -> None:
    names = ("OrderedMapping.keys", "OrderedMapping.values")
    outcome = filtered(names, (KEYS, VALUES, NEVER_CALLED), (ORDERED,))
    assert lines(outcome) == (NEVER_CALLED,)


def test_an_excepted_name_matching_no_finding_is_reported() -> None:
    names = ("OrderedMapping.keys", "OrderedMapping.items")
    outcome = filtered(names, (KEYS,), (ORDERED,))
    assert lines(outcome) == (
        (
            f"exceptions.toml ({ORDERED}): unused name `OrderedMapping.items`"
            " matches no finding; fix: remove it from `names`"
        ),
    )
    assert outcome.findings == FrozenList(
        values.Finding(
            rule="unused",
            message=line,
            path=EXCEPTIONS,
        )
        for line in lines(outcome)
    )
    assert_lines_name_the_fix(
        FrozenList(
            finding
            for _, _, finding in (
                line.partition(": ") for line in lines(outcome)
            )
        ),
    )


def test_names_in_a_file_vulture_did_not_read_are_not_reported() -> None:
    outcome = filtered(
        ("OrderedMapping.items",), (), (PurePosixPath("tests/test_a.py"),)
    )
    assert lines(outcome) == ()


PROBE: Final = PurePosixPath("src/ordered/test_probe.py")
PROBE_SOURCE: Final = """\
from ordered._ordered import OrderedMapping


def test_keys():
    assert OrderedMapping().keys() == ()
"""


def check(
    side: Side,
    pattern: str,
    names: Iterable[str],
    findings: Iterable[str],
) -> FrozenList[str]:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: named_entry(pattern, names),
        ORDERED: ORDERED_SOURCE,
        PROBE: PROBE_SOURCE,
    })
    stdin = "".join(f"{finding}\n" for finding in findings)
    return lines(swept(texts, stdin, side, ORDERED, PROBE))


def stale_name(pattern: str, name: str) -> str:
    return (
        f"exceptions.toml ({pattern}): unused name `{name}` matches no finding;"
        " fix: remove it from `names`"
    )


BOTH: Final = "src/ordered/*.py"
TESTS_ONLY: Final = "src/ordered/test_*.py"


def test_a_name_is_stale_only_on_the_side_that_holds_its_item() -> None:
    names = ("OrderedMapping.keys",)
    assert check("sources", BOTH, names, (KEYS,)) == ()
    assert check("tests", BOTH, names, ()) == ()


def test_a_name_of_an_item_in_a_test_file_is_stale_only_on_the_tests_side() -> (
    None
):
    names = ("test_keys",)
    assert check("tests", BOTH, names, ()) == (stale_name(BOTH, "test_keys"),)
    assert check("sources", BOTH, names, ()) == ()


def test_a_name_no_file_defines_is_stale_on_every_side_its_path_covers() -> (
    None
):
    names = ("OrderedMapping.items",)
    stale = (stale_name(BOTH, "OrderedMapping.items"),)
    assert check("sources", BOTH, names, ()) == stale
    assert check("tests", BOTH, names, ()) == stale


def test_a_typo_in_an_exception_covering_only_tests_fails_unused_tests() -> (
    None
):
    names = ("test_kyes",)
    stale = (stale_name(TESTS_ONLY, "test_kyes"),)
    assert check("tests", TESTS_ONLY, names, ()) == stale
    assert check("sources", TESTS_ONLY, names, ()) == ()


def test_vulture_stale_broad_entries_require_a_completed_scope() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry("src/**", rule="unused")
        + entry("src/a.py", rule="unused")
        + entry("**/*.py", rule="unused"),
        PurePosixPath("src/a.py"): "def live():\n    return 1\n",
        PurePosixPath("tests/test_a.py"): "def test_live():\n    live()\n",
    })
    paths = (PurePosixPath("src/a.py"), PurePosixPath("tests/test_a.py"))
    live = "src/a.py:1: unused function 'live' (60% confidence)\n"
    assert lines(swept(texts, live, "sources", *paths)) == ()
    found = lines(swept(texts, "", "sources", *paths))
    first, second = found
    assert "exceptions.toml (src/**, unused)" in first
    assert "exceptions.toml (src/a.py, unused)" in second


MIXED: Final = (
    PurePosixPath("app/core.py"),
    PurePosixPath("tests/test_core.py"),
)
UNUSED_F: Final = "app/core.py:5: unused function 'f' (60% confidence)\n"


@pytest.mark.parametrize(
    ("side", "glob", "pairing"),
    FrozenList((
        ("sources", "**", SweepPairing.REQUIRED),
        ("tests", "**", SweepPairing.INDEPENDENT),
        ("sources", "app/**", SweepPairing.INDEPENDENT),
    )),
)
def test_sources_pair_with_tests_only_under_an_unused_glob_over_both(
    side: Side,
    glob: str,
    *,
    pairing: SweepPairing,
) -> None:
    entries = load(entry(glob, rule="unused")).entries
    assert pairs_tests(side, entries=entries, paths=MIXED) is (
        pairing is SweepPairing.REQUIRED
    )


@pytest.mark.parametrize(
    ("report", "other", "pairing", "status"),
    FrozenList((
        ("", None, SweepPairing.INDEPENDENT, 0),
        ("", None, SweepPairing.REQUIRED, 1),
        ("", FrozenList[str](), SweepPairing.REQUIRED, 0),
        (UNUSED_F, FrozenList[str](), SweepPairing.REQUIRED, 1),
        (UNUSED_F, None, SweepPairing.INDEPENDENT, 1),
    )),
)
def test_a_sweep_fails_on_findings_or_a_pairing_without_the_other_side(
    report: str,
    other: OrderedSequence[str] | None,
    *,
    pairing: SweepPairing,
    status: int,
) -> None:
    ran = Swept(
        side="sources",
        paths=FrozenList(MIXED),
        report=report,
        other=FrozenList(other) if other is not None else None,
    )
    outcome = swept_outcome(
        ran,
        texts=FrozenOrderedDict(),
        exceptions=load(None),
        pairing=pairing,
    )
    assert outcome.status == status
    assert len(outcome.lines) == int(bool(report))


def test_items_name_every_binding_by_its_enclosing_scopes() -> None:
    source = (
        "import a.b\n"
        "import c.d as e\n"
        "from f import g\n"
        "class A:\n"
        "    def m(self, z):\n"
        "        self.y = z\n"
        "        print(z)\n"
    )
    assert FrozenList(
        item.dotted() for item in items(PurePosixPath("a.py"), text=source)
    ) == (
        "A",
        "a",
        "e",
        "g",
        "A.m",
        "A.m.self",
        "A.m.z",
        "A.m.y",
    )
    assert FrozenList(
        item.dotted()
        for item in items(PurePosixPath("a.py"), text="class A: x = 1\n")
    ) == ("A", "A.x")


SOURCE: Final = "class A:\n    def f(self):\n        pass\n"
UNUSED_METHOD: Final = "unused method 'f' (60% confidence)"


@pytest.mark.parametrize(
    ("line", "texts", "found"),
    FrozenList((
        (
            f"a\\b.py:2: {UNUSED_METHOD}",
            FrozenOrderedDict.of({PurePosixPath("a/b.py"): SOURCE}),
            Finding(
                line="",
                file=PurePosixPath("a/b.py"),
                kind="method",
                item=dotted("A.f"),
                number=2,
                message=UNUSED_METHOD,
            ),
        ),
        (
            f"a.py:2: {UNUSED_METHOD}",
            FrozenOrderedDict[PurePosixPath, str](),
            Finding(
                line="",
                file=PurePosixPath("a.py"),
                kind="method",
                item=dotted("f"),
                number=2,
                message=UNUSED_METHOD,
            ),
        ),
        (
            f"a.py:x: {UNUSED_METHOD}",
            FrozenOrderedDict[PurePosixPath, str](),
            Finding(
                line="",
                file=PurePosixPath("a.py"),
                kind="method",
                item=dotted("f"),
                number=None,
                message=UNUSED_METHOD,
            ),
        ),
        (
            "a.py:2:'f'",
            FrozenOrderedDict[PurePosixPath, str](),
            Finding(
                line="",
                file=PurePosixPath("a.py"),
                kind="",
                item=dotted("f"),
                number=2,
                message="'f'",
            ),
        ),
        (
            "a.py:2: unused function 'f' (see 'g': 1)",
            FrozenOrderedDict[PurePosixPath, str](),
            Finding(
                line="",
                file=PurePosixPath("a.py"),
                kind="function",
                item=dotted("f"),
                number=2,
                message="unused function 'f' (see 'g': 1)",
            ),
        ),
    )),
)
def test_a_vulture_line_parses_into_a_finding(
    line: str,
    texts: OrderedMapping[PurePosixPath, str],
    found: Finding,
) -> None:
    assert finding_of(line, texts=texts) == amend(found, to(Finding, line=line))


def test_pytest_runs_no_variable() -> None:
    finding = Finding(
        line="",
        file=PurePosixPath("tests/test_a.py"),
        kind="variable",
        item=dotted("test_x"),
    )
    assert run_by_pytest(finding) is False


def test_filter_vulture_reports_each_kept_finding_as_unused() -> None:
    report = "app/core.py:5: unused function 'f' (60% confidence)\n"
    message = "unused function 'f' (60% confidence)"
    assert swept(FrozenOrderedDict(), report, "sources").findings == (
        values.Finding(
            rule="unused",
            message=message,
            path=PurePosixPath("app/core.py"),
            line=5,
        ),
    )


def test_a_finding_on_the_other_side_keeps_a_broad_exception_live() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry("**/*.py", rule="unused"),
        PurePosixPath("tests/test_a.py"): "def helper():\n    pass\n",
    })
    paths = FrozenList((
        PurePosixPath("src/a.py"),
        PurePosixPath("tests/test_a.py"),
    ))
    found = "tests/test_a.py:1: unused function 'helper' (60% confidence)"
    ran = Swept(
        side="sources",
        paths=paths,
        report="",
        other=FrozenList((found,)),
    )
    exceptions = load(texts.get(EXCEPTIONS))
    assert filter_vulture(ran, texts=texts, exceptions=exceptions).lines == ()
    alone = Swept(side="sources", paths=paths, report="", other=FrozenList())
    first, *_ = filter_vulture(
        alone,
        texts=texts,
        exceptions=exceptions,
    ).lines
    assert "exceptions.toml (**/*.py, unused)" in first
