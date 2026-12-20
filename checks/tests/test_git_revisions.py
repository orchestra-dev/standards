from pathlib import Path

import pygit2
from standards_testkit.worktrees import commit_index

from checks.runtime.git import resolved


def test_a_revision_resolves_to_its_commit(tmp_path: Path) -> None:
    _ = pygit2.init_repository(str(tmp_path))
    assert resolved(tmp_path, revision="HEAD") is None
    head = commit_index(tmp_path)
    assert resolved(tmp_path, revision="HEAD") == head
    assert resolved(tmp_path, revision=head[:12]) == head
    assert resolved(tmp_path, revision="HEAD^{tree}") is None
    assert resolved(tmp_path, revision="--all") is None
