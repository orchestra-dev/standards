from pathlib import Path

from standards_testkit.shells import shell
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenOrderedDict

from checks.cli import commanded
from tests.web_fixtures import web_fixture


def test_the_generator_skips_fixture_and_specification_diagrams(
    tmp_path: Path,
) -> None:
    markers = web_fixture(
        "test_architecture/the-generator-skips-fixture-and-specification-diagrams-markers.html"
    )
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": 'specs = "docs"\nfixtures = ["tests/data"]\n',
            "pyproject.toml": '[tool.importlinter]\nroot_package = "example_app"\n',
            "src/example_app/__init__.py": "",
            "docs/design.md": markers,
            "tests/data/README.md": markers,
            "README.md": markers,
        }),
    )
    command = ("generate", "architecture")
    assert commanded(shell(root), given=command) == 0
    first = (root / "README.md").read_bytes()
    assert b"mermaid" in first
    assert commanded(shell(root), given=command) == 0
    assert (root / "README.md").read_bytes() == first
    assert (root / "docs/design.md").read_text() == markers
    assert (root / "tests/data/README.md").read_text() == markers
