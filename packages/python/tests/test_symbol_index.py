from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final
lazy from ast import Module
lazy from collections.abc import Iterator

from checks.base.comments import ParseStatus
from checks.languages.judging import readable_texts
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import dotted, entry, ok
from standards_testkit.shells import context
from standards_testkit.worktrees import commit_index, tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict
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
        assert isinstance(clean, bool_rules.FileScan)
        assert isinstance(broken, bool_rules.FileScan)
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
        assert isinstance(raw, bool_rules.FileScan)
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
    for path, text in sources.items():
        scan = bool_rules.file_findings(
            root,
            path=path,
            text=text,
            index=visit,
            excluded=bool_rules.NO_EXCLUSIONS,
        )
        assert scan.parse_status is ParseStatus.COMPLETE
    assert next(expected, None) is None


def evaluation(root: Path) -> Context:
    destination = root.parent / f"{root.name}-observations"
    destination.mkdir(exist_ok=True)
    return replace(
        context(root),
        mode="run",
        environment=FrozenOrderedDict.of({
            "LIBRARIAN_PAIRED_EVIDENCE": str(destination),
            "LIBRARIAN_PAIRED_RUNNER_REVISION": "a" * 40,
        }),
    )


def evaluated(
    root: Path,
    *,
    files: OrderedSequence[PurePosixPath],
) -> bool_rules.Scan:
    given = evaluation(root)
    return ok(bool_rules_judged(given, files=files))


def fresh_scan(
    root: Path,
    *,
    files: OrderedSequence[PurePosixPath],
) -> bool_rules.Scan:
    given = context(root)
    return ok(bool_rules_judged(given, files=files))


def visits(scan: bool_rules.Scan) -> Iterator[PurePosixPath]:
    return (
        path
        for path, result in scan.files.items()
        if isinstance(result, bool_rules.FileScan)
    )


def test_boolean_scan_reuses_only_unchanged_proven_callers(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            API: REQUIRED,
            "second.py": "def unrelated(name: str) -> str: return name\n",
        }),
    )
    first = evaluated(root, files=FILES)
    assert FrozenList(visits(first)) == FILES
    assert first.outcome().status == 0
    again = evaluated(root, files=FILES)
    assert not FrozenList(visits(again))
    assert FrozenList(again.reasons.values()) == ("proven",) * len(FILES)
    assert again.outcome() == first.outcome()
    write(root, files=FrozenOrderedDict.of({API: LOOSE}))
    changed = evaluated(root, files=FILES)
    assert FrozenList(visits(changed)) == FILES[:2]
    assert FrozenList(changed.reasons.values()) == (
        "file-changed",
        "import-changed",
        "proven",
    )
    fresh = fresh_scan(root, files=FILES)
    assert FrozenList(visits(fresh)) == FILES
    assert fresh.outcome() == changed.outcome()
    (finding,) = changed.outcome().findings
    assert (finding.path, finding.rule) == (
        PurePosixPath("first.py"),
        "bool-parameter",
    )


def test_reuse_tracks_new_indirect_stubs_and_incomplete_imports(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            API: "from provider import Flag\n",
            "first.py": "from shared import Flag\ndef show(value: Flag): ...\n",
            "second.py": "def other(value: str): ...\n",
        }),
    )
    selected = FILES[1:]
    caller, _ = selected
    first = evaluated(root, files=selected)
    assert FrozenList(visits(first)) == selected
    unchanged = evaluated(root, files=selected)
    assert not FrozenList(visits(unchanged))
    for provider, source, status in (
        ("provider.py", "from builtins import int as Flag\n", 0),
        ("provider.pyi", "from builtins import bool as Flag\n", 1),
        ("provider.pyi", "Flag = (\n", 0),
        ("provider.pyi", "Flag = (\n", 0),
        ("provider.pyi", "from builtins import int as Flag\n", 0),
    ):
        write(root, files=FrozenOrderedDict.of({provider: source}))
        scan = evaluated(root, files=selected)
        assert FrozenList(visits(scan)) == (caller,)
        assert scan.outcome().status == status
        assert scan.outcome() == fresh_scan(root, files=selected).outcome()
    repaired = evaluated(root, files=selected)
    assert not FrozenList(visits(repaired))


def test_reuse_keeps_waived_and_incomplete_scans_out_of_evidence(
    tmp_path: Path,
) -> None:
    waiver = entry("first.py", rule="bool-parameter")
    root = callers(tmp_path, exceptions=waiver)
    write(root, files=FrozenOrderedDict.of({"second.py": "def broken(\n"}))
    for _ in range(2):
        scan = evaluated(root, files=FILES[1:])
        assert FrozenList(visits(scan)) == FILES[1:]
        assert scan.outcome().status == 0
    write(root, files=FrozenOrderedDict.of({"exceptions.toml": ""}))
    restored = evaluated(root, files=FILES[1:])
    assert FrozenList(visits(restored)) == FILES[1:]
    assert restored.outcome().status == 1
    write(root, files=FrozenOrderedDict.of({API: REQUIRED, "second.py": USE}))
    clean = evaluated(root, files=FILES)
    assert clean.outcome().status == 0
    write(root, files=FrozenOrderedDict.of({"exceptions.toml": waiver}))
    stale = evaluated(root, files=FILES)
    assert not FrozenList(visits(stale))
    assert stale.outcome().status == 1
    assert any("matches no finding" in line for line in stale.outcome().lines)


def test_reuse_requires_a_local_run_and_the_current_toolchain(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    given = evaluation(root)
    first = ok(bool_rules_judged(given, files=FILES))
    assert FrozenList(visits(first)) == FILES
    for restricted in (
        replace(given, mode="queue"),
        replace(given, mode="verify"),
        replace(
            given,
            environment=given.environment
            | FrozenOrderedDict.of({"CI": "true"}),
        ),
        replace(
            given,
            environment=given.environment
            | FrozenOrderedDict.of({"STANDARDS_VERIFIED_RECEIPT": "untrusted"}),
        ),
    ):
        scan = ok(bool_rules_judged(restricted, files=FILES))
        assert FrozenList(visits(scan)) == FILES
        assert FrozenList(scan.reasons.values()) == ("unenforced",) * len(FILES)
    different = replace(given, pins=replace(given.pins, PYTHON="3.16"))
    changed = ok(bool_rules_judged(different, files=FILES))
    assert FrozenList(visits(changed)) == FILES
    assert FrozenList(changed.reasons.values()) == ("context-changed",) * len(
        FILES
    )


def test_registered_checker_reports_actual_visits_and_evidence(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    _ = commit_index(root)
    given = evaluation(root)
    rows = root.parent / f"{root.name}-observations" / "boolean.jsonl"
    rule = rules(given).get("bool-rules")
    assert rule is not None
    first = ok(rule.judge(given, files=FILES) > run(core_limit=1))
    assert first.status == 1
    raw = rows.read_text(encoding="utf-8")
    assert raw.count('"record":"visit"') == 3
    assert raw.count('"rule":"bool-parameter"') == 2
    rows.unlink()
    assert ok(rule.judge(given, files=FILES) > run(core_limit=1)) == first
    observed = rows.read_text(encoding="utf-8")
    assert observed.count('"record":"visit"') == 2
    assert observed.count('"record":"reuse"') == 1
    assert observed.count('"reason":"proven"') == 1
    assert '"context_sha256":"' in observed
    assert '"validation_seconds":' in observed


def test_reuse_rebuilds_file_roles_and_checks_every_selected_path(
    tmp_path: Path,
) -> None:
    shell = PurePosixPath("src/app/shell.py")
    other = PurePosixPath("src/app/core.py")
    files = FrozenList((shell, other))
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[[tool.importlinter.contracts]]\ntype = "layers"\ncontainers = ["app"]\nlayers = ["shell", "core"]\n',
            str(
                shell
            ): "from typing import TypedDict\nclass Wire(TypedDict):\n    active: bool\n",
            str(other): "def value() -> str: return 'ok'\n",
        }),
    )
    first = evaluated(root, files=files)
    assert FrozenList(visits(first)) == files
    assert first.outcome().status == 0
    fewer = evaluated(root, files=files[:1])
    assert not FrozenList(visits(fewer))
    assert FrozenList(fewer.files) == (shell,)
    restored = evaluated(root, files=files)
    assert FrozenList(visits(restored)) == (other,)
    write(root, files=FrozenOrderedDict.of({"pyproject.toml": ""}))
    changed = evaluated(root, files=files)
    assert FrozenList(visits(changed)) == (shell,)
    assert changed.reasons.get(shell) == "role-changed"
    assert changed.outcome() == fresh_scan(root, files=files).outcome()
    (finding,) = changed.outcome().findings
    assert finding.rule == "bool-field"


def test_snapshot_drift_refuses_the_verdict_and_the_new_proof(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    given = evaluation(root)
    write(root, files=FrozenOrderedDict.of({"second.py": "x = 1\n"}))
    changed = bool_rules_judged(given, files=FILES)
    assert isinstance(changed, Err)
    assert "inputs changed" in changed.error.message
    current = evaluated(root, files=FILES)
    assert FrozenList(visits(current)) == FILES


def test_interrupted_import_search_cannot_prove_a_clean_caller(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    selected = FILES[1:]
    initial = evaluated(root, files=selected)
    assert initial.outcome().status == 0
    shadow = root / "src" / "shared.pyi"
    shadow.parent.mkdir()
    shadow.symlink_to(shadow)
    for _ in range(2):
        interrupted = evaluated(root, files=selected)
        assert FrozenList(visits(interrupted)) == selected
        assert (
            interrupted.outcome() == fresh_scan(root, files=selected).outcome()
        )
    shadow.unlink()
    restored = evaluated(root, files=selected)
    assert FrozenList(visits(restored)) == selected
    assert restored.outcome() == initial.outcome()


def test_broken_package_preserves_the_child_finding_without_proving_absence(
    tmp_path: Path,
) -> None:
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            "visible/__init__.py": "def invalid(\n",
            "visible/provider.py": "from builtins import bool as Flag\n",
            "first.py": "from visible.provider import Flag\ndef show(value: Flag): ...\n",
        }),
    )
    files = FrozenList((PurePosixPath("first.py"),))
    scan = evaluated(root, files=files)
    (finding,) = scan.outcome().findings
    assert (finding.rule, finding.line) == ("bool-parameter", 2)
    write(
        root,
        files=FrozenOrderedDict.of({
            "visible/provider.py": "from builtins import int as Flag\n",
        }),
    )
    for _ in range(2):
        clean = evaluated(root, files=files)
        assert clean.outcome().status == 0
        assert FrozenList(visits(clean)) == files
