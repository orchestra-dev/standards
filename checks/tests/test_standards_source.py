from pathlib import Path

from standards_testkit.worktrees import write
from std import runtime
from std.collections import FrozenOrderedDict
from std.result import value

from checks.runtime.standards_source import installed_identity


def test_installed_identity_uses_the_consumer_s_resolved_source_revisions(
    tmp_path: Path,
) -> None:
    lock = """\
version = 1

[[package]]
name = "checks"
version = "0.1.0"
source = { git = "https://example.invalid/standards?rev=main&subdirectory=checks#1111111111111111111111111111111111111111" }

[[package]]
name = "standards-rust"
version = "0.1.0"
source = { git = "https://example.invalid/standards?rev=main&subdirectory=packages/rust#2222222222222222222222222222222222222222" }
"""
    write(tmp_path, files=FrozenOrderedDict.of({"uv.lock": lock}))
    assert value(
        installed_identity(tmp_path, language="rust") > runtime.run
    ) == (
        "checks@1111111111111111111111111111111111111111,"
        "standards-rust@2222222222222222222222222222222222222222"
    )
