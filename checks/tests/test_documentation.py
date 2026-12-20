from pathlib import Path, PurePosixPath

from standards_testkit.helpers import ok
from standards_testkit.worktrees import tracked_project
from std import runtime
from std.collections import FrozenOrderedDict

from checks.languages.documentation import budgeted, generate, markdown_digest
from checks.rules.docs.doc_links import scope_of
from tests.web_fixtures import web_fixture


def test_rewriting_and_checking_a_diagram_share_the_same_source(
    tmp_path: Path,
) -> None:
    module = "src/example_app/shell.py"
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.importlinter]\nroot_package = "example_app"\n',
            "src/example_app/__init__.py": "",
            "src/example_app/core.py": "",
            module: "from example_app import core\n",
            "README.md": ("prose\n" * 20)
            + web_fixture(
                "test_architecture/rewriting-and-checking-a-diagram-share-the-same-source-root.html"
            )
            + web_fixture(
                "test_architecture/rewriting-and-checking-a-diagram-share-the-same-source-root-3.html"
            ),
        }),
    )
    readme = root / "README.md"
    scope = scope_of((PurePosixPath("README.md"),), prefix=PurePosixPath())
    assert ok(generate(root, name="architecture") > runtime.run) == (
        "README.md",
    )
    first = readme.read_bytes()
    assert ok(generate(root, name="architecture") > runtime.run) == ()
    assert readme.read_bytes() == first
    assert ok(budgeted(root, scope=scope) > runtime.run).status == 0
    current = ok(markdown_digest(root, scope=scope) > runtime.run)

    _ = (root / module).write_text("")
    assert ok(markdown_digest(root, scope=scope) > runtime.run) != current
    assert any(
        "checks generate architecture" in finding.message
        for finding in ok(budgeted(root, scope=scope) > runtime.run).findings
    )
    assert readme.read_bytes() == first


def test_generating_a_diagram_is_deferred_until_the_command_runs(
    tmp_path: Path,
) -> None:
    root = tracked_project(
        tmp_path / "project",
        files=FrozenOrderedDict.of({
            "README.md": web_fixture(
                "test_architecture/rewriting-and-checking-a-diagram-share-the-same-source-root.html"
            )
            + "old\n"
            + web_fixture(
                "test_architecture/rewriting-and-checking-a-diagram-share-the-same-source-root-3.html"
            ),
            "pyproject.toml": '[tool.importlinter]\nroot_package = "example"\n',
            "example/__init__.py": "",
        }),
    )
    readme = root / "README.md"
    before = readme.read_bytes()
    pending = generate(root, name="architecture")
    assert readme.read_bytes() == before
    assert ok(pending > runtime.run) == ("README.md",)
    assert b"old" not in readme.read_bytes()
