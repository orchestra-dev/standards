from pathlib import Path

import pygit2
import pytest
from standards_testkit.shells import committed
from std.collections import FrozenList, FrozenOrderedDict

from checks.runtime.reconcile_outcomes.program import historical_project


@pytest.mark.parametrize("layout", FrozenList(("nested", "sibling", "in-tree")))
def test_historical_outcome_plans_use_the_standards_checkout_for_the_revision(
    tmp_path: Path,
    layout: str,
) -> None:
    project = tmp_path / "project"
    historical = tmp_path / "merge-tree"
    revision = committed(
        project,
        files=FrozenOrderedDict.of({"standards/checks/pyproject.toml": ""}),
    )
    source = (
        project / "standards"
        if layout == "in-tree"
        else (project if layout == "nested" else tmp_path) / ".standards"
    )
    if layout != "in-tree":
        assert committed(
            source, files=FrozenOrderedDict.of({"checks/pyproject.toml": ""})
        )
    repo = pygit2.Repository(project)
    _ = repo.add_worktree("historical", str(historical))
    linked = pygit2.Repository(historical)
    linked.set_head(pygit2.Oid(hex=revision))
    assert linked.head_is_detached
    selected = historical_project(historical, project=project, source=source)
    expected = historical / "standards" if layout == "in-tree" else source
    assert selected == expected / "checks"
    assert (selected / "pyproject.toml").is_file()
