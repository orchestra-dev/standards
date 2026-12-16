from typing import Final
lazy from pathlib import Path

from checks.base.values import Failed
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import entry
from standards_testkit.shells import checked, log, real, reported_findings
from standards_testkit.worktrees import tracked_project
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)

RULE: Final = """\
id: {rule}
language: python
severity: error
message: print writes past the logger
note: log through the logger
metadata:
  topic: naming
rule:
  pattern: print($$$ARGS)
"""
SOURCE: Final = """\
def shout():
    print("hi")


def whisper():
    print("lo")
"""
OWN: Final = FrozenOrderedDict.of({
    "lint/sgconfig.yml": "ruleDirs:\n  - rules\n",
    "lint/rules/no-print.yml": RULE.format(rule="no-print"),
    "app/main.py": SOURCE,
})
CLASH: Final = (
    "lint/rules/no-print.yml: project rule `assert-meaningful` reuses the id"
    " of the standards rule "
)


def excepted(name: str) -> FrozenOrderedDict[str, str]:
    row = entry("app/main.py", rule="no-print") + f'names = ["{name}"]\n'
    return FrozenOrderedDict.of({**OWN, "exceptions.toml": row})


def found(root: Path, *, files: OrderedMapping[str, str]) -> FrozenList[str]:
    return FrozenList(
        reported_findings(
            "python",
            root=root,
            files=files,
            rules=FrozenOrderedSet(("no-print",)),
            tools=SUBPROCESSES,
        )
    )


def test_a_project_rule_reports_its_findings(tmp_path: Path) -> None:
    assert found(tmp_path / "project", files=OWN) == (
        "app/main.py:2: no-print",
        "app/main.py:6: no-print",
    )


def test_an_exception_waives_the_item_it_names(tmp_path: Path) -> None:
    assert found(tmp_path / "project", files=excepted("shout")) == (
        "app/main.py:6: no-print",
    )


def test_a_stale_exception_of_a_project_rule_fails(tmp_path: Path) -> None:
    *reported, stale = found(tmp_path / "project", files=excepted("mumble"))
    assert stale.startswith("exceptions.toml:")
    assert len(reported) == 2


def test_the_exceptions_check_knows_a_project_rule(tmp_path: Path) -> None:
    project = tracked_project(tmp_path / "project", files=excepted("shout"))
    given = real(project, tools=SUBPROCESSES)
    _ = checked("python", check="exceptions", given=given)
    assert "no-print): unknown rule" not in log(given, check="exceptions")


def test_a_project_rule_reusing_a_standards_id_fails_naming_both(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        **OWN,
        "lint/rules/no-print.yml": RULE.format(rule="assert-meaningful"),
    })
    project = tracked_project(tmp_path / "project", files=files)
    given = real(project, tools=SUBPROCESSES)
    verdict = checked("python", check="rules", given=given)
    assert isinstance(verdict.status, Failed)
    assert log(given, check="rules").startswith(CLASH)
    assert "config/rules/rules/assert-meaningful.yml" in log(
        given,
        check="rules",
    )
