from typing import Final
lazy from pathlib import Path

from checks.base.values import Failed
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import entry
from standards_testkit.shells import checked, log, real, reported_findings
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

LIBRARY: Final = """\
pub fn draft() {
    todo!()
}

pub fn sketch() {
    todo!()
}
"""
CLASHES_WITH: Final = (
    "packages/rust/src/standards_rust/config/rules/rules/array-type.yml; fix: give the project"
    " rule its own id"
)


def rule(name: str) -> str:
    return (
        f"id: {name}\nlanguage: rust\nseverity: error\n"
        "message: todo! panics when it runs\nnote: finish the function\n"
        "metadata:\n  topic: naming\nrule:\n  pattern: todo!()\n"
    )


def project(name: str, *, exceptions: str = "") -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "src/lib.rs": LIBRARY,
        "lint/sgconfig.yml": "ruleDirs:\n  - rules\n",
        "lint/rules/unfinished.yml": rule(name),
        "exceptions.toml": exceptions,
    })


def named(item: str) -> str:
    return entry("src/lib.rs", rule="unfinished") + f'names = ["{item}"]\n'


def reported(root: Path, *, exceptions: str = "") -> FrozenList[str]:
    reported = reported_findings(
        "rust",
        root=root,
        files=project("unfinished", exceptions=exceptions),
        rules=FrozenOrderedSet(("unfinished",)),
        tools=SUBPROCESSES,
    )
    return FrozenList(reported)


def test_a_project_rule_s_finding_is_waived_by_its_item(tmp_path: Path) -> None:
    assert reported(tmp_path / "all") == (
        "src/lib.rs:2: unfinished",
        "src/lib.rs:6: unfinished",
    )
    assert reported(tmp_path / "one", exceptions=named("draft")) == (
        "src/lib.rs:6: unfinished",
    )


def test_a_row_naming_no_finding_of_a_project_rule_fails(
    tmp_path: Path,
) -> None:
    *found, stale = reported(tmp_path / "stale", exceptions=named("polish"))
    assert len(found) == 2
    assert stale.startswith("exceptions.toml:")


def test_a_project_rule_may_not_take_a_standards_rule_s_id(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path / "clash", files=project("array-type"))
    given = real(
        root,
        tools=SUBPROCESSES,
    )
    assert isinstance(
        checked("rust", check="rules", given=given).status,
        Failed,
    )
    (first, *_) = log(given, check="rules").splitlines()
    assert first.startswith("lint/rules/unfinished.yml: project rule")
    assert first.endswith(CLASHES_WITH)
