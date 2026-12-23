from pathlib import PurePosixPath
from typing import Final
lazy from ast import Module
lazy from pathlib import Path

from checks.base.comments import ParseStatus
from checks.languages.judging import readable_texts
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import dotted, entry, load, ok
from standards_testkit.shells import context
from standards_testkit.worktrees import tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err
from std.runtime import run
lazy from checks.plan.declaration import Context
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSequence

from standards_python.languages.python import (
    bool_rules_judged,
    rules,
    symbol_rules_judged,
)
from standards_python.rules import bool_rules

API: Final = "shared.py"
LOOSE: Final = (
    "from builtins import bool as Flag\n"
    "def normalize(text: str) -> str: return text.strip()\n"
)
REQUIRED: Final = (
    "from builtins import int as Flag\n"
    "def normalize(*, text: str) -> str: return text.strip()\n"
)
USE: Final = (
    "from shared import Flag, normalize\n"
    "def name(debug: Flag) -> str:\n"
    "    return normalize(text='item')\n"
)
FILES: Final = FrozenList(map(PurePosixPath, (API, "first.py", "second.py")))


def callers(directory: Path, *, exceptions: str = "") -> Path:
    return tracked_project(
        directory,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            "exceptions.toml": exceptions,
            API: LOOSE,
            "first.py": USE,
            "second.py": USE,
        }),
    )


def test_only_a_parsed_file_can_have_a_clean_boolean_scan(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({"first.py": "def broken(\n"}))
    given = context(root)
    selected = FILES[:2]
    for _ in range(2):
        scan = ok(bool_rules_judged(given, files=selected))
        assert FrozenList(scan.files) == selected
        clean, broken = scan.files.values()
        assert clean.parse_status is ParseStatus.COMPLETE
        assert broken.parse_status is ParseStatus.PARTIAL
        assert not clean.findings
        assert not broken.findings
        assert scan.outcome().status == 0


def test_two_callers_see_changes_to_an_import_on_the_next_check(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    given = context(root)
    symbols = ok(symbol_rules_judged(given, files=FILES))
    booleans = ok(bool_rules_judged(given, files=FILES)).outcome()
    assert FrozenList(
        (str(item.path), item.line, item.rule) for item in symbols.findings
    ) == (
        ("first.py", 3, "positional-single-argument"),
        ("second.py", 3, "positional-single-argument"),
    )
    assert FrozenList(
        (str(item.path), item.line, item.rule) for item in booleans.findings
    ) == (
        ("first.py", 2, "bool-parameter"),
        ("second.py", 2, "bool-parameter"),
    )
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    assert not ok(symbol_rules_judged(given, files=FILES)).findings
    assert not ok(bool_rules_judged(given, files=FILES)).outcome().findings
    write(root, files=FrozenOrderedDict.of({API: LOOSE}))
    assert ok(symbol_rules_judged(given, files=FILES)) == symbols
    assert ok(bool_rules_judged(given, files=FILES)).outcome() == booleans


def test_two_importers_keep_independent_exceptions(tmp_path: Path) -> None:
    waiver = entry("first.py", rule="positional-single-argument") + entry(
        "second.py", rule="bool-parameter"
    )
    root = callers(tmp_path, exceptions=waiver)
    given = context(root)
    (symbol,) = ok(symbol_rules_judged(given, files=FILES)).findings
    (boolean,) = ok(bool_rules_judged(given, files=FILES)).outcome().findings
    assert (symbol.path, symbol.line) == (PurePosixPath("second.py"), 3)
    assert (boolean.path, boolean.line) == (PurePosixPath("first.py"), 2)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    for result in (
        ok(symbol_rules_judged(given, files=FILES)),
        ok(bool_rules_judged(given, files=FILES)).outcome(),
    ):
        assert result.status == 1
        assert any("matches no finding" in line for line in result.lines)


def test_waived_boolean_parameters_keep_each_item_and_position(
    tmp_path: Path,
) -> None:
    root = callers(
        tmp_path, exceptions=entry("first.py", rule="bool-parameter")
    )
    write(
        root,
        files=FrozenOrderedDict.of({
            "first.py": "def show(debug: bool): ...\ndef save(force: bool): ...\n"
        }),
    )
    given = context(root)
    path = PurePosixPath("first.py")
    files = FrozenList((path,))
    first = ok(bool_rules_judged(given, files=files))
    second = ok(bool_rules_judged(given, files=files))
    for scan in (first, second):
        assert scan.outcome().status == 0
        (raw,) = scan.files.values()
        assert raw.parse_status is ParseStatus.COMPLETE
        assert FrozenList(
            (item.item, item.line, item.column) for item in raw.findings
        ) == ((dotted("show"), 1, 9), (dotted("save"), 2, 9))
    write(root, files=FrozenOrderedDict.of({"exceptions.toml": ""}))
    restored = ok(bool_rules_judged(given, files=files))
    assert restored.files == first.files
    outcome = restored.outcome()
    assert FrozenList(
        (item.path, item.line, item.rule) for item in outcome.findings
    ) == ((path, 1, "bool-parameter"), (path, 2, "bool-parameter"))
    show, save, _ = outcome.lines
    assert show.startswith("first.py:1:10:")
    assert save.startswith("first.py:2:10:")


def test_boolean_scan_reports_the_path_and_offset_of_invalid_text(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    _ = (root / "second.py").write_bytes(b"# \xff\n")
    result = bool_rules_judged(context(root), files=FILES)
    assert isinstance(result, Err)
    assert (
        result.error.message
        == "second.py is not UTF-8: invalid start byte at byte 2"
    )


def assert_boolean_field(
    given: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    reported: PurePosixPath,
) -> None:
    scan = ok(bool_rules_judged(given, files=files))
    assert FrozenList(scan.files) == files
    assert FrozenList(
        (path, item.line)
        for path, raw in scan.files.items()
        for item in raw.findings
    ) == ((reported, 3),)
    rule = rules(given).get("bool-rules")
    assert rule is not None
    outcome = ok(rule.judge(given, files=files) > run(core_limit=1))
    assert scan.outcome() == outcome
    (finding,) = outcome.findings
    assert (finding.path, finding.rule, finding.line) == (
        reported,
        "bool-field",
        3,
    )


def test_boolean_scan_uses_the_current_files_and_shell_contract(
    tmp_path: Path,
) -> None:
    core = PurePosixPath("src/app/core.py")
    shell = PurePosixPath("src/app/shell.py")
    wire = "from typing import TypedDict\nclass Wire(TypedDict):\n    enabled: bool\n"
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            str(core): wire,
            str(shell): wire,
        }),
    )
    given = context(root)
    assert_boolean_field(given, files=FrozenList((shell,)), reported=shell)
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": (
                '[[tool.importlinter.contracts]]\ntype = "layers"\n'
                'containers = ["app"]\nlayers = ["shell", "core"]\n'
            )
        }),
    )
    assert_boolean_field(given, files=FrozenList((core, shell)), reported=core)


def test_fresh_boolean_scan_indexes_each_source_once(tmp_path: Path) -> None:
    root = callers(tmp_path)
    expected = iter(FILES)

    def visit(tree: Module, path: PurePosixPath) -> SymbolKinds:
        assert path == next(expected, None)
        return symbol_kinds(tree, file=root / path, root=root)

    sources = ok(readable_texts(root, paths=FILES))
    scan = bool_rules.run(
        root,
        sources=sources,
        shell=FrozenOrderedSet(),
        exceptions=load(None),
        index=visit,
    )
    assert FrozenList(scan.files) == FILES
    assert next(expected, None) is None
