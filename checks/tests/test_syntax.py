from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.core.verification import LocalCheck
from librarian.shell.process_inputs import process_store
from standards_testkit.helpers import entry, ok
from standards_testkit.shells import context, log
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.verification import LocalBinding

from checks.base.values import Failed, Passed
from checks.languages.scanning import (
    ItemMatching,
    Scan,
    scanned,
    validate_scans,
)
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context

LEFT: Final = PurePosixPath("src/left.ts")
RIGHT: Final = PurePosixPath("src/right.ts")
CONFIG: Final = "ruleDirs: [rules]\nutilDirs: [utils]\n"
RULE: Final = """\
id: debug
language: typescript
severity: error
message: remove debug call
rule:
  matches: logger
"""
UTILITY: Final = """\
id: logger
language: typescript
rule:
  pattern: debug($A)
"""
ITEM: Final = """\
id: item
language: typescript
severity: hint
message: function
rule:
  kind: function_declaration
  has: { field: name, pattern: $NAME }
"""
DATA: Final = Path(__file__).parent / "data/syntax"
PROFILE: Final = ProcessProfile(isolation=Isolation.NAMESPACES)


def local(root: Path) -> Context:
    tracked(root)
    return replace(
        context(root),
        process=PROFILE,
        local=LocalCheck("typescript rules"),
        jobs=2,
    )


@pytest.fixture
def checked(tmp_path: Path) -> Context:
    return local_clone(tmp_path)


def declared(given: Context) -> FrozenList[Scan]:
    return FrozenList((
        Scan(
            config=given.project.parent / "sgconfig.yml",
            files=FrozenOrderedSet((LEFT, RIGHT)),
            item_matching=ItemMatching.NAMED,
            grammar="typescript",
        ),
    ))


def scan(given: Context) -> Verdict:
    work = scanned(given, scans=declared, selected=FrozenList())
    return ok(work > runtime.run)


def validated(given: Context) -> LocalBinding | None:
    verify = replace(given, process=None)
    work = validate_scans(verify, scans=declared, selected=FrozenList())
    return ok(work > runtime.run)


def report(given: Context) -> str:
    return log(given, check="rules")


def test_clean_files_reuse_across_environment_changes(checked: Context) -> None:
    first = scan(checked)
    assert isinstance(first.status, Passed)
    assert first.local is not None
    assert "fresh=2 reused=0" in report(checked)

    changed_environment = replace(
        checked, environment=FrozenOrderedDict((("TZ", "other"),))
    )
    assert scan(changed_environment).local == first.local
    assert "fresh=0 reused=2" in report(checked)
    assert validated(checked) == first.local


def test_an_edit_only_runs_its_file_and_raw_findings_always_run(
    checked: Context,
) -> None:
    first = scan(checked)
    _ = (checked.project / RIGHT).write_bytes(
        (DATA / "finding.ts").read_bytes()
    )
    assert validated(checked) is None
    edited = local(checked.project)
    assert validated(edited) is None
    for _ in range(2):
        result = scan(edited)
        assert isinstance(result.status, Failed)
        assert first.local != result.local == validated(edited)
        assert "fresh=1 reused=1" in report(edited)
        assert f"reuse clean {LEFT}" in report(edited)
        assert f"scan findings {RIGHT}" in report(edited)
        (finding,) = result.findings
        assert finding.rule == "debug"
        assert finding.path == RIGHT
    assert report(edited).count(f"scan findings {RIGHT}") == 2


def test_clean_evidence_never_crosses_worktrees(
    checked: Context,
    tmp_path: Path,
) -> None:
    first = scan(checked)
    assert first.local
    other = tmp_path / "elsewhere"
    other.mkdir()
    another = local_clone(other)
    assert validated(another) is None
    assert scan(another).local != first.local
    assert "fresh=2 reused=0" in report(another)


def local_clone(folder: Path) -> Context:
    project = repository(folder)
    clean = (DATA / "clean.ts").read_text(encoding="utf-8")
    write(
        project,
        files=FrozenOrderedDict.of({str(LEFT): clean, str(RIGHT): clean}),
    )
    write(
        folder,
        files=FrozenOrderedDict.of({
            "sgconfig.yml": CONFIG,
            "rules/debug.yml": RULE,
            "rules/item.yml": ITEM,
            "utils/logger.yml": UTILITY,
        }),
    )
    return local(project)


def test_verification_requires_the_current_rules_and_shared_resources(
    checked: Context,
) -> None:
    first = scan(checked)
    assert first.local
    for name in (
        "sgconfig.yml",
        "rules/debug.yml",
        "rules/item.yml",
        "utils/logger.yml",
    ):
        path = checked.project.parent / name
        data = path.read_bytes()
        _ = path.write_bytes(data + b"\n")
        assert validated(checked) is None
        _ = path.write_bytes(data)
        assert validated(checked) == first.local
    helper = checked.project.parent / "utils/logger.yml"
    _ = helper.write_text(UTILITY.replace("debug($A)", "'1'"))
    result = scan(checked)
    assert result.local != first.local
    assert isinstance(result.status, Failed)
    assert report(checked).count("fresh=2 reused=0") == 2


def test_rule_addition_and_file_edit_select_different_work_in_one_pass(
    checked: Context,
) -> None:
    assert scan(checked).local
    root = checked.project
    extra = root.parent / "rules/extra.yml"
    _ = extra.write_text(RULE.replace("id: debug", "id: extra"))
    _ = (root / LEFT).write_bytes((DATA / "finding.ts").read_bytes())
    edited = local(root)
    assert validated(edited) is None
    result = scan(edited)
    assert isinstance(result.status, Failed)
    assert result.local is not None
    assert result.local == validated(edited)
    assert FrozenOrderedSet(
        item.rule for item in result.findings
    ) == FrozenOrderedSet(("debug", "extra"))
    assert "evaluated_rules=3 retained_rules=1" in report(edited)
    assert scan(edited).findings == result.findings
    assert "fresh=1 reused=1 evaluated_rules=2 retained_rules=2" in report(
        edited
    )


def test_removing_a_rule_keeps_complete_clean_results(
    checked: Context,
) -> None:
    extra = checked.project.parent / "rules/extra.yml"
    _ = extra.write_text(RULE.replace("id: debug", "id: extra"))
    original = scan(checked)
    assert original.local is not None
    extra.unlink()
    assert validated(checked) is None
    removed = scan(checked)
    assert isinstance(removed.status, Passed)
    assert removed.local is not None
    assert removed.local != original.local
    assert removed.local == validated(checked)
    assert "fresh=0 reused=2 evaluated_rules=0 retained_rules=2" in report(
        checked
    )


def test_a_changed_rule_must_still_compile_on_clean_files(
    checked: Context,
) -> None:
    root = checked.project.parent
    _ = (root / "rules/extra.yml").write_text(
        RULE.replace("id: debug", "id: extra")
    )
    assert scan(checked).local
    _ = (root / "rules/debug.yml").write_text("id: [")
    assert validated(checked) is None
    failed = scan(checked)
    assert isinstance(failed.status, Failed)
    assert failed.local is None
    assert "syntax execution failed" in report(checked)


def test_named_exceptions_keep_the_item_pass_and_recheck_raw_matches(
    checked: Context,
) -> None:
    root = checked.project
    _ = (root / LEFT).write_bytes((DATA / "finding.ts").read_bytes())
    _ = (root / "exceptions.toml").write_text(
        entry(str(LEFT), rule="debug") + "names = ['apply']\n"
    )
    given = local(root)
    for _ in range(2):
        verdict = scan(given)
        assert isinstance(verdict.status, Passed)
        assert verdict.local is not None
        assert validated(given) == verdict.local
    assert report(given).count(f"syntax 0 scan findings {LEFT}") == 2
    assert report(given).count(f"syntax items-0 scan findings {LEFT}") == 2
    assert f"0 reuse clean {RIGHT}" in report(given)


def test_recovered_source_never_becomes_a_clean_result(
    checked: Context,
) -> None:
    _ = (checked.project / LEFT).write_text("function broken(")
    given = local(checked.project)
    for _ in range(2):
        assert scan(given).local
    assert report(given).count(f"scan incomplete {LEFT}") == 2
    assert f"reuse clean {RIGHT}" in report(given)


def test_missing_private_evidence_forces_fresh_evaluation(
    checked: Context,
) -> None:
    assert scan(checked).local
    store = process_store(checked.project, check=checked.local)
    assert store is not None
    store.location.path.unlink()
    assert validated(checked) is None
    assert scan(checked).local
    assert report(checked).count("fresh=2 reused=0") == 2


def test_a_broken_registry_cannot_publish_or_reuse_prior_clean_files(
    checked: Context,
) -> None:
    assert scan(checked).local
    _ = (checked.project.parent / "rules/item.yml").write_text("id: [")
    assert validated(checked) is None
    result = scan(checked)
    assert isinstance(result.status, Failed)
    assert result.local is None
    assert "syntax execution failed" in report(checked)
    assert validated(checked) is None


def test_different_scanner_version_cannot_validate_an_earlier_receipt(
    checked: Context,
) -> None:
    assert scan(checked).local
    changed = replace(checked.pins, AST_GREP="different")
    assert validated(replace(checked, pins=changed)) is None


def test_unknown_globs_and_linked_rules_cannot_confirm_the_scan(
    checked: Context,
) -> None:
    assert scan(checked).local
    root = checked.project.parent
    config = root / "sgconfig.yml"
    _ = config.write_text(CONFIG + "languageGlobs: {TypeScript: ['*.rs']}\n")
    assert validated(checked) is None
    _ = config.write_text(CONFIG)
    assert validated(checked)
    rule = root / "rules/debug.yml"
    rule.unlink()
    rule.symlink_to(config)
    assert validated(checked) is None
