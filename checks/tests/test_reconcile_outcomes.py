from pathlib import Path

import pytest
from standards_testkit.shells import committed
from std.collections import FrozenList

from checks.runtime import reconcile_outcomes


@pytest.mark.parametrize("layout", FrozenList(("nested", "sibling", "in-tree")))
def test_historical_outcome_plans_use_the_standards_checkout_for_the_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    project = tmp_path / "project"
    historical = tmp_path / "merge-tree"
    revision = committed(
        project,
        files={"README.md": "project", "standards/checks/pyproject.toml": ""},
    )
    source = project / "standards"
    if layout != "in-tree":
        source = (project if layout == "nested" else tmp_path) / ".standards"
        assert committed(source, files={"checks/pyproject.toml": ""})
    expected = historical / "standards" if layout == "in-tree" else source
    command = reconcile_outcomes.command

    def launch(program: str, *arguments: str, cwd: str | None = None) -> str:
        if program != "uv":
            return command(program, *arguments, cwd=cwd)
        assert cwd == str(historical)
        selected = Path(arguments[arguments.index("--project") + 1])
        assert (selected / "pyproject.toml").is_file()
        return str(selected)

    monkeypatch.chdir(project)
    monkeypatch.setattr(reconcile_outcomes, "standards", lambda: source)
    monkeypatch.setattr(reconcile_outcomes, "command", launch)
    plan = tmp_path / "merge-plan.json"
    reconcile_outcomes.plan_merge(plan, revision=revision)
    assert plan.read_text(encoding="utf-8") == str(expected / "checks")
