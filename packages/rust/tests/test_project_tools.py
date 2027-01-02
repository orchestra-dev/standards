from pathlib import PurePosixPath
from sys import executable
lazy from pathlib import Path

from checks.base.schema import EMPTY_MAPPING
from checks.runtime.git import git
from checks.runtime.process import run
from std.collections import FrozenList

from standards_rust.rules.cargo import workspace
from tests.texts import read_metadata


def test_project_tools_can_reuse_the_checks_helpers(tmp_path: Path) -> None:
    assert git(EMPTY_MAPPING, "init", directory=str(tmp_path)).returncode == 0
    assert git(
        EMPTY_MAPPING,
        "config",
        "user.email",
        directory=str(tmp_path),
    ).stdout == ("checks@standards.invalid\n")
    metadata = (
        '{"packages":[{"name":"member",'
        '"manifest_path":"/project/member/Cargo.toml"}],'
        '"workspace_root":"/project"}'
    )
    result = run(executable, "-c", f"print({metadata!r})")
    assert result.returncode == 0
    packages = workspace(read_metadata(result.stdout))
    assert FrozenList.of(
        (package.name, package.path) for package in packages
    ) == (("member", PurePosixPath("member")),)
