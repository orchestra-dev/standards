from pathlib import Path

from standards_testkit.helpers import GIT

from checks.runtime.git import git, resolved


def test_a_revision_resolves_to_its_commit(tmp_path: Path) -> None:
    directory = str(tmp_path)
    _ = git(GIT, "init", "-q", directory=directory)
    assert resolved(tmp_path, revision="HEAD") is None
    _ = git(
        GIT,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "first",
        directory=directory,
    )
    head = git(GIT, "rev-parse", "HEAD", directory=directory).stdout.strip()
    assert resolved(tmp_path, revision="HEAD") == head
    assert resolved(tmp_path, revision=head[:12]) == head
    assert resolved(tmp_path, revision="HEAD^{tree}") is None
    assert resolved(tmp_path, revision="--all") is None
