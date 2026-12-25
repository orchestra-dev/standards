from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final
lazy from ast import Module
lazy from collections.abc import Iterator

from checks.base.comments import ParseStatus
from checks.languages.judging import readable_texts
from librarian.core.verification import LocalCheck
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import dotted, entry, ok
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
    symbol_scan,
)
from standards_python.rules import bool_rules, scans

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
        assert isinstance(clean, scans.FileScan)
        assert isinstance(broken, scans.FileScan)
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
        assert isinstance(raw, scans.FileScan)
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


def local_context(
    given: Context,
    *,
    check: str = "python bool-rules",
) -> Context:
    return replace(given, local=LocalCheck(check))


def evaluated(
    root: Path,
    *,
    files: OrderedSequence[PurePosixPath],
) -> scans.Scan:
    given = local_context(context(root))
    return ok(bool_rules_judged(given, files=files))


def fresh_scan(
    root: Path,
    *,
    files: OrderedSequence[PurePosixPath],
) -> scans.Scan:
    given = context(root)
    return ok(bool_rules_judged(given, files=files))


def visits(scan: scans.Scan) -> Iterator[PurePosixPath]:
    return (
        path
        for path, result in scan.files.items()
        if isinstance(result, scans.FileScan)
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


def test_local_proof_is_a_result_of_each_completed_scan(tmp_path: Path) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    given = context(root)
    rule = rules(given).get("bool-rules")
    assert rule is not None
    assert rule.validate is not None
    local = local_context(given)
    first = ok(rule.judge(local, files=FILES) > run(core_limit=1))
    assert first.local is not None
    assert first.local == rule.validate(local, files=FILES)
    again = ok(rule.judge(local, files=FILES) > run(core_limit=1))
    assert again.local == first.local
    assert again.lines != first.lines
    for other in (given, local_context(given, check="python symbol-rules")):
        fresh = ok(rule.judge(other, files=FILES) > run(core_limit=1))
        assert fresh.local is None


def test_only_local_scans_with_the_same_toolchain_can_reuse(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    first = evaluated(root, files=FILES)
    assert FrozenList(visits(first)) == FILES
    unchanged = evaluated(root, files=FILES)
    assert not FrozenList(visits(unchanged))
    given = context(root)
    for environment in (
        given.environment,
        FrozenOrderedDict.of({"CI": "true"}),
        FrozenOrderedDict.of({"STANDARDS_VERIFIED_RECEIPT": "untrusted"}),
    ):
        restricted = replace(given, environment=environment)
        scan = ok(bool_rules_judged(restricted, files=FILES))
        assert FrozenList(visits(scan)) == FILES
        assert FrozenList(scan.reasons.values()) == ("unenforced",) * len(FILES)
    different = replace(given, pins=replace(given.pins, PYTHON="3.16"))
    local = local_context(different)
    changed = ok(bool_rules_judged(local, files=FILES))
    assert FrozenList(visits(changed)) == FILES
    assert FrozenList(changed.reasons.values()) == ("context-changed",) * len(
        FILES
    )


def test_registered_checker_scans_fresh_with_clean_proofs(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    first = evaluated(root, files=FILES)
    assert FrozenList(visits(first)) == FILES
    second = evaluated(root, files=FILES)
    assert FrozenList(visits(second)) == FILES[1:]
    fresh = fresh_scan(root, files=FILES)
    assert FrozenList(visits(fresh)) == FILES
    assert fresh.files == first.files
    given = context(root)
    rule = rules(given).get("bool-rules")
    assert rule is not None
    outcome = ok(rule.judge(given, files=FILES) > run(core_limit=1))
    assert outcome == fresh.outcome() == second.outcome()
    assert len(outcome.findings) == 2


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
    given = context(root)
    write(root, files=FrozenOrderedDict.of({"second.py": "x = 1\n"}))
    changed = bool_rules_judged(local_context(given), files=FILES)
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


def symbols(
    root: Path,
    *,
    files: OrderedSequence[PurePosixPath] = FILES,
) -> scans.Scan:
    given = local_context(context(root), check="python symbol-rules")
    checked = symbol_scan(given, files=files)
    result = ok(checked)
    plain = context(root)
    fresh = ok(symbol_rules_judged(plain, files=files))
    assert result.outcome() == fresh
    return result


def test_local_body_edit_keeps_callers_that_only_need_the_imported_flag(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    cold = evaluated(root, files=FILES)
    assert FrozenList(visits(cold)) == FILES
    edited = REQUIRED.replace("strip", "lower")
    write(root, files=FrozenOrderedDict.of({API: edited}))
    booleans = evaluated(root, files=FILES)
    assert FrozenList(visits(booleans)) == FILES[:1]
    assert booleans.outcome() == fresh_scan(root, files=FILES).outcome()
    write(
        root, files=FrozenOrderedDict.of({API: edited.replace("int", "bool")})
    )
    changed = evaluated(root, files=FILES)
    assert FrozenList(visits(changed)) == FILES
    verdict = changed.outcome()
    assert verdict == fresh_scan(root, files=FILES).outcome()
    assert (
        FrozenList(
            item.path
            for item in verdict.findings
            if item.rule == "bool-parameter"
        )
        == FILES[1:]
    )


def test_symbol_scan_requires_the_file_it_opens_for_parameters(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(root, files=FrozenOrderedDict.of({API: REQUIRED}))
    cold = symbols(root)
    assert FrozenList(visits(cold)) == FILES
    warm = symbols(root)
    assert not FrozenList(visits(warm))
    edited = REQUIRED.replace("strip", "lower")
    write(root, files=FrozenOrderedDict.of({API: edited}))
    changed = symbols(root)
    assert FrozenList(visits(changed)) == FILES
    assert changed.outcome() == cold.outcome()


def test_source_membership_invalidates_only_its_readers(tmp_path: Path) -> None:
    root = callers(tmp_path)
    extra = PurePosixPath("other.py")
    write(
        root,
        files=FrozenOrderedDict.of({
            API: REQUIRED,
            "second.py": "def show(value: str) -> str: return value\n",
            str(extra): "name = 'unrelated'\n",
        }),
    )
    cold = symbols(root)
    assert FrozenList(visits(cold)) == FILES
    expanded = symbols(root, files=FrozenList((*FILES, extra)))
    assert FrozenList(visits(expanded)) == (extra,)
    reduced = symbols(root, files=FILES[1:])
    assert FrozenList(visits(reduced)) == (PurePosixPath("first.py"),)
    restored = symbols(root)
    assert FrozenList(visits(restored)) == FILES[:2]
    assert restored.outcome() == cold.outcome()


def test_symbol_policy_rechecks_the_apis_that_control_findings(
    tmp_path: Path,
) -> None:
    routes = (
        "def executed(argv, **options): ...\n"
        "class ToFile: ...\n"
        "MERGED = sentinel()\n"
        "checked = step(success)\n"
    )
    file = PurePosixPath("src/runner.py")
    files = FrozenList((file,))
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            "std/__init__.py": "",
            "std/command.py": routes
            + "def command_logged(argv, **opts): ...\n",
            str(
                file
            ): "from std.command import command_logged\ncommand_logged(argv, log=out)\n",
        }),
    )
    cold = symbols(root, files=files)
    assert not cold.outcome().findings
    warm = symbols(root, files=files)
    assert not FrozenList(visits(warm))
    write(root, files=FrozenOrderedDict.of({"std/command.py": routes}))
    changed = symbols(root, files=files)
    assert FrozenList(visits(changed)) == files
    assert changed.reasons.get(file) == "context-changed"
    (finding,) = changed.outcome().findings
    assert finding.rule == "logged-command"


def test_symbol_callers_follow_parameter_changes_and_source_membership(
    tmp_path: Path,
) -> None:
    root = callers(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            API: REQUIRED,
            "second.py": "def show(value: str) -> str: return value\n",
        }),
    )
    _ = evaluated(root, files=FILES)
    first = symbols(root)
    assert FrozenList(visits(first)) == FILES
    warm = symbols(root)
    assert not FrozenList(visits(warm))
    write(root, files=FrozenOrderedDict.of({API: LOOSE}))
    changed = symbols(root)
    assert FrozenList(visits(changed)) == FILES[:2]
    (finding,) = changed.outcome().findings
    assert finding.rule == "positional-single-argument"
    assert finding.path == PurePosixPath("first.py")
    subset = symbols(root, files=FILES[1:])
    assert not subset.outcome().findings
    same = symbols(root, files=FILES[1:])
    assert not FrozenList(visits(same))
    restored = symbols(root)
    assert restored.outcome() == changed.outcome()


def test_symbol_scan_rechecks_enum_bases_and_reexports(tmp_path: Path) -> None:
    base = "from enum import Enum as Base\n"
    root = callers(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "base.py": base,
            API: "from base import Base\nclass Op(Base):\n    A = 'a'\n    B = 'b'\n",
            "first.py": (
                "from shared import Op\n"
                "def route(op, value):\n"
                "    match op:\n"
                "        case Op.A: return alpha(value)\n"
                "        case Op.B: return beta(value)\n"
            ),
            "second.py": "x = 3\n",
        }),
    )
    cold = symbols(root)
    assert not cold.outcome().findings
    warm = symbols(root)
    assert not FrozenList(visits(warm))
    write(
        root,
        files=FrozenOrderedDict.of({
            "base.py": "from enum import StrEnum as Base\n"
        }),
    )
    changed = symbols(root)
    (finding,) = changed.outcome().findings
    assert finding.rule == "match-string-dispatch"
    assert finding.path in FrozenList(visits(changed))
    write(root, files=FrozenOrderedDict.of({"base.py": "from enum import (\n"}))
    _ = symbols(root)
    broken = symbols(root)
    assert PurePosixPath("first.py") in FrozenList(visits(broken))


def test_symbol_scan_keeps_suite_boundaries_current_across_helpers(
    tmp_path: Path,
) -> None:
    declared = FrozenOrderedDict.of({
        "src/app/__init__.py": "",
        "src/app/shell/__init__.py": "",
        "src/app/shell/db.py": "VALUE = 1\n",
        "src/app/shell/fs.py": "VALUE = 2\n",
        "tests/helper.py": "from app.shell import db\n",
        "tests/test_store.py": "import helper\n",
    })
    root = tracked_project(
        tmp_path,
        files=declared
        | FrozenOrderedDict.of({
            "pyproject.toml": (
                '[tool.importlinter]\nroot_package = "app"\n'
                '[[tool.importlinter.contracts]]\nname = "Layers"\ntype = "layers"\n'
                'containers = ["app"]\nlayers = ["shell", "core"]\n'
            )
        }),
    )
    paths = FrozenList(map(PurePosixPath, declared))
    initial = symbols(root, files=paths)
    assert not initial.outcome().findings
    warm = symbols(root, files=paths)
    assert not FrozenList(visits(warm))
    write(
        root,
        files=FrozenOrderedDict.of({
            "tests/helper.py": "from app.shell import db, fs\n"
        }),
    )
    changed = symbols(root, files=paths)
    (finding,) = changed.outcome().findings
    assert finding.path == PurePosixPath("tests/test_store.py")
    assert finding.path in FrozenList(visits(changed))


def test_symbol_scan_never_proves_waived_or_unparsed_files(
    tmp_path: Path,
) -> None:
    waiver = entry("first.py", rule="positional-single-argument")
    root = callers(tmp_path, exceptions=waiver)
    write(root, files=FrozenOrderedDict.of({"second.py": "def broken(\n"}))
    for _ in range(2):
        scan = symbols(root)
        assert scan.outcome().status == 0
        assert FrozenOrderedSet(FILES[1:]) <= FrozenOrderedSet(visits(scan))
    write(root, files=FrozenOrderedDict.of({API: REQUIRED, "second.py": USE}))
    _ = symbols(root)
    stale = symbols(root)
    assert not FrozenList(visits(stale))
    assert stale.outcome().status == 1
    assert any("matches no finding" in line for line in stale.outcome().lines)
