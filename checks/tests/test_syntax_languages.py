from dataclasses import replace
from pathlib import Path, PurePosixPath
from sys import get_int_max_str_digits, set_int_max_str_digits
from typing import Final, assert_never

import pytest
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.core.verification import LocalCheck
from standards_testkit.helpers import ok
from standards_testkit.shells import context, log
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from std.collections import OrderedMapping

from checks.base import ast_grep
from checks.languages.scan_process import installed
from checks.languages.scanning import ItemMatching, Scan, ast_grep_report
from checks.runtime.process import run
from checks.runtime.schemas import DECODERS, known
lazy from checks.base.ast_grep import RuleGrammar
lazy from checks.plan.declaration import Context

DATA: Final = Path(__file__).parent / "data/syntax"
RULE: Final = """\
id: diagnostic
language: {grammar}
severity: error
message: remove $ARG
note: use a constant
metadata: {{ min_file_count: 1 }}
rule:
  pattern: report($ARG)
"""
GRAMMARS: Final = FrozenList((
    ("python", "py"),
    ("typescript", "ts"),
    ("tsx", "tsx"),
    ("rust", "rs"),
))


def prepare(
    folder: Path,
    *,
    grammar: RuleGrammar,
    files: OrderedMapping[str, str],
) -> tuple[Context, Scan]:
    root = repository(folder)
    write(root, files=files)
    tracked(root)
    write(
        folder,
        files=FrozenOrderedDict.of({
            "sgconfig.yml": "ruleDirs: [rules]\n"
            + (
                "languageGlobs: {Python: ['*.pyw']}\n"
                if grammar == "python"
                else ""
            ),
            "rules/diagnostic.yml": RULE.format(grammar=grammar),
        }),
    )
    given = replace(
        context(root),
        process=ProcessProfile(isolation=Isolation.NAMESPACES),
        local=LocalCheck(f"{grammar} rules"),
        jobs=2,
    )
    scan = Scan(
        config=folder / "sgconfig.yml",
        grammar=grammar,
        item_matching=ItemMatching.UNNAMED,
        files=FrozenOrderedSet(map(PurePosixPath, files)),
        shipped=FrozenOrderedSet(("diagnostic",)),
    )
    return given, scan


def native(given: Context, *, scan: Scan) -> str:
    binary = ok(installed(given.pins.AST_GREP))
    assert binary is not None
    command = scan.command(ast_grep.WITHOUT_ITEMS)
    result = run(
        str(binary),
        *command.arguments(scan.config, inspect=()),
        cwd=str(given.project),
    )
    assert result.returncode == 1, result.stderr
    return result.stdout


def local(given: Context, *, scan: Scan) -> ast_grep.Scanned:
    result = ast_grep_report(given, scans=FrozenList((scan,)))
    observed = ok(result > runtime.run)
    assert observed.local is not None
    return observed


def matches(text: str) -> FrozenList[ast_grep.Match]:
    records = known(DECODERS, wanted=ast_grep.wanted(text))
    return ok(ast_grep.parsed(text, records=records))


def sources(grammar: RuleGrammar, *, suffix: str) -> tuple[str, str]:
    match grammar:
        case "python":
            return "value = 1", "é = 1; report(23)"
        case "rust":
            return "fn main() {}", "fn main() { let é = 1; report(23); }"
        case "typescript" | "tsx":
            clean = DATA / "clean.ts"
            finding = DATA / f"report.{suffix}"
            return clean.read_text(encoding="utf-8"), finding.read_text(
                encoding="utf-8"
            )
        case _:
            assert_never(grammar)


@pytest.mark.parametrize(("grammar", "suffix"), GRAMMARS)
def test_native_and_repeated_local_results_agree(
    tmp_path: Path,
    grammar: RuleGrammar,
    suffix: str,
) -> None:
    clean, finding = sources(grammar, suffix=suffix)
    given, scan = prepare(
        tmp_path,
        grammar=grammar,
        files=FrozenOrderedDict.of({
            f"safe.{suffix}": clean,
            f"flagged.{suffix}": finding,
            f"incomplete.{suffix}": "broken(",
        }),
    )
    expected = matches(native(given, scan=scan))
    assert len(expected) == 1
    first = local(given, scan=scan)
    repeated = local(given, scan=scan)
    assert first.local == repeated.local
    assert matches(first.report) == matches(repeated.report) == expected
    decisions = log(given, check="rules")
    assert decisions.count(f"scan findings flagged.{suffix}") == 2
    assert decisions.count(f"scan incomplete incomplete.{suffix}") == 2
    assert decisions.count(f"scan clean safe.{suffix}") == 1
    assert decisions.count(f"reuse clean safe.{suffix}") == 1


def paired_rules(
    folder: Path,
    *,
    grammar: RuleGrammar,
    suffix: str,
) -> tuple[Context, Scan]:
    clean, finding = sources(grammar, suffix=suffix)
    given, scan = prepare(
        folder,
        grammar=grammar,
        files=FrozenOrderedDict.of({
            f"safe.{suffix}": clean,
            f"flagged.{suffix}": finding,
        }),
    )
    before = RULE.format(grammar=grammar).replace("report(", "absent(")
    write(
        folder,
        files=FrozenOrderedDict.of({
            "rules/diagnostic.yml": before,
            "rules/stable.yml": before.replace("id: diagnostic", "id: stable"),
        }),
    )
    return given, replace(
        scan, shipped=FrozenOrderedSet(("diagnostic", "stable"))
    )


@pytest.mark.parametrize(("grammar", "suffix"), GRAMMARS)
def test_editing_one_rule_matches_a_fresh_native_scan(
    tmp_path: Path,
    grammar: RuleGrammar,
    suffix: str,
) -> None:
    given, scan = paired_rules(tmp_path, grammar=grammar, suffix=suffix)
    first = local(given, scan=scan)
    assert not first.report
    definition = tmp_path / "rules/diagnostic.yml"
    _ = definition.write_text(RULE.format(grammar=grammar))
    changed = local(given, scan=scan)
    expected = matches(native(given, scan=scan))
    assert len(expected) == 1
    assert changed.local != first.local
    assert matches(changed.report) == expected
    repeated = local(given, scan=scan)
    assert repeated.local == changed.local
    assert matches(repeated.report) == expected
    decisions = log(given, check="rules")
    assert "fresh=2 reused=0 evaluated_rules=4 retained_rules=0" in decisions
    assert "fresh=2 reused=0 evaluated_rules=2 retained_rules=2" in decisions
    assert "fresh=1 reused=1 evaluated_rules=2 retained_rules=2" in decisions


def test_a_changed_python_parser_limit_requires_a_fresh_scan(
    tmp_path: Path,
) -> None:
    given, scan = prepare(
        tmp_path,
        grammar="python",
        files=FrozenOrderedDict.of({"n.py": "n = " + "1" * 1000}),
    )
    original = get_int_max_str_digits()
    try:
        set_int_max_str_digits(4300)
        first = local(given, scan=scan)
        assert local(given, scan=scan).local == first.local
        set_int_max_str_digits(640)
        assert local(given, scan=scan).local != first.local
    finally:
        set_int_max_str_digits(original)
    decisions = log(given, check="rules")
    assert "scan clean n.py" in decisions
    assert "reuse clean n.py" in decisions
    assert "scan incomplete n.py" in decisions
